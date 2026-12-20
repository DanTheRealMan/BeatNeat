"""Plugins that propose: the manifest, its permissions and the grants (phase 1, the guards)."""

from __future__ import annotations

import pytest
from tests.plugin_fixtures import manifest_text

from beatneat.domain.plugin_manifest import (
    AUDIO_WITH_NETWORK,
    PluginGrants,
    PluginManifestError,
    PluginPermissions,
    api_supported,
    default_grants,
    effective_limits,
    grants_from_document,
    grants_from_keys,
    parse_manifest,
    permission_lines,
    update_grants,
)


@pytest.mark.parametrize("namespace", ("mp3-cleaner", "beatneat"))
def test_manifest_keeps_the_signed_world(namespace: str) -> None:
    text = manifest_text().replace("mp3-cleaner:plugin", f"{namespace}:plugin")
    assert parse_manifest(text).document()["world"] == f"{namespace}:plugin@1.0.0"
    for invalid in ("beatneat:plugin@2.0.0", "another:plugin@1.0.0", "beatneat:other@1.0.0"):
        with pytest.raises(PluginManifestError, match="world"):
            parse_manifest(text.replace(f"{namespace}:plugin@1.0.0", invalid))


def test_the_designs_example_manifest_parses_with_its_permissions() -> None:
    manifest = parse_manifest(manifest_text())
    assert manifest.id == "example-tag-tidy"
    assert manifest.version_key == (1, 2, 0)
    assert manifest.permissions == PluginPermissions(
        library_metadata="tags", propose_tags=("title",), write_reports=True
    )
    assert [item.key for item in manifest.contributions] == ["title-spacing"]
    assert manifest.contributions[0].batch == "tracks"
    assert manifest.document()["permissions"]["propose_tags"] == ["title"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"extra": 'homepage = "https://x.example"\n'}, "Unknown entries"),
        ({"plugin_id": "Example_Tag"}, "lower case"),
        ({"plugin_id": "a" * 49}, "lower case"),
        ({"version": "1.2"}, "three numbers"),
        ({"name": "Tidy (dh)"}, "internal names"),
        ({"name": "tidy_titles"}, "internal names"),
        ({"name": "Tidy · copy"}, "cannot read"),
        ({"permissions": 'library_metadata = "everything"\n'}, "tags or tags_and_paths"),
        ({"permissions": 'propose_tags = ["lyrics"]\n'}, "tag fields Review shows"),
        ({"permissions": 'network = ["127.0.0.1"]\n'}, "never an address"),
        ({"permissions": 'network = ["localhost"]\n'}, "never an address"),
        ({"permissions": 'network = ["api.example.org:443"]\n'}, "never an address"),
        ({"permissions": 'read_audio = "yes"\n'}, "true or false"),
        ({"permissions": "secret_store = true\n"}, "Unknown entries"),
    ],
)
def test_a_manifest_this_version_does_not_understand_is_refused(
    change: dict[str, str], message: str
) -> None:
    with pytest.raises(PluginManifestError, match=message):
        parse_manifest(manifest_text(**change))


def test_contributions_propose_only_what_their_plugin_requests() -> None:
    contribution = (
        '[[contributions]]\nkind = "check"\nkey = "caps"\nname = "Capitals"\n'
        'entry = "caps"\nproposes = ["album"]\n'
    )
    with pytest.raises(PluginManifestError, match="requests permission"):
        parse_manifest(manifest_text(contributions=contribution))
    report = (
        '[[contributions]]\nkind = "report"\nkey = "summary"\nname = "Summary"\n'
        'entry = "summary"\nproposes = ["title"]\n'
    )
    with pytest.raises(PluginManifestError, match="reports are read-only"):
        parse_manifest(manifest_text(contributions=report))


def test_typed_options_never_hold_secrets_and_albums_batch() -> None:
    contribution = (
        '[[contributions]]\nkind = "check"\nkey = "caps"\nname = "Capitals"\n'
        'entry = "caps"\nproposes = ["title"]\nbatch = "album"\n'
        '[[contributions.options]]\nkey = "minimum"\nname = "Minimum length"\n'
        'type = "integer"\ndefault = 3\nminimum = 1\nmaximum = 10\n'
    )
    manifest = parse_manifest(manifest_text(contributions=contribution))
    assert manifest.contributions[0].batch == "album"
    assert manifest.contributions[0].options[0].default == 3
    secret = contribution.replace('key = "minimum"', 'key = "api-key"')
    with pytest.raises(PluginManifestError, match="never hold keys"):
        parse_manifest(manifest_text(contributions=secret))


def test_the_api_range_is_checked_against_this_hosts_api() -> None:
    assert api_supported(">=1.0,<2.0")
    assert not api_supported(">=1.1")
    assert not api_supported(">=2.0,<3.0")
    with pytest.raises(PluginManifestError, match="clauses"):
        api_supported("1.0")
    with pytest.raises(PluginManifestError, match="API range"):
        parse_manifest(manifest_text().replace('api = ">=1.0,<2.0"', 'api = "~1.0"'))


def test_grants_are_never_more_than_requested() -> None:
    requested = PluginPermissions(
        library_metadata="tags_and_paths",
        read_audio=True,
        network=("api.example.org",),
        propose_tags=("title", "album"),
    )
    narrower = grants_from_keys(["library_metadata:tags", "propose_tags:title"])
    narrower.check_within(requested)
    for keys, message in (
        (["write_reports"], "Write reports"),
        (["network:other.example.org"], "declares"),
        (["propose_tags:genre"], "fields the plugin requests"),
        (["read_audio", "network:api.example.org"], "Send what it hears"),
        ([AUDIO_WITH_NETWORK], "only with Read audio"),
    ):
        with pytest.raises(PluginManifestError, match=message):
            grants_from_keys(keys).check_within(requested)
    with pytest.raises(PluginManifestError, match="Unknown grant"):
        grants_from_keys(["delete_files"])


def test_audio_with_network_is_a_separate_grant_with_a_warning_naming_the_hosts() -> None:
    requested = PluginPermissions(read_audio=True, network=("api.example.org",))
    grants = grants_from_keys(["read_audio", "network:api.example.org", AUDIO_WITH_NETWORK])
    grants.check_within(requested)
    lines = {line.grant: line for line in permission_lines(requested, grants)}
    assert lines[AUDIO_WITH_NETWORK].granted
    assert "api.example.org" in str(lines[AUDIO_WITH_NETWORK].warning)
    # A stored set that broke the rule gives a run no audio.
    broken = PluginGrants(read_audio=True, network=("api.example.org",))
    assert broken.effective().read_audio is False


def test_default_grants_leave_audio_and_hosts_unticked() -> None:
    requested = PluginPermissions(
        read_audio=True, network=("services.example.org",), propose_tags=("date",)
    )
    grants = default_grants(requested)
    assert grants.grant_keys() == ("library_metadata:tags", "propose_tags:date")
    assert grants_from_document(grants.document()) == grants


def test_an_updates_new_permissions_start_unticked() -> None:
    previous = grants_from_keys(["library_metadata:tags_and_paths", "propose_tags:title"])
    requested = PluginPermissions(
        library_metadata="tags", propose_tags=("title", "album"), write_reports=True
    )
    grants = update_grants(previous, requested)
    assert grants.grant_keys() == ("library_metadata:tags", "propose_tags:title")


def test_a_plugins_own_limits_only_lower_the_settings() -> None:
    limits = effective_limits(
        per_run=500,
        per_day=2000,
        batch_seconds=60,
        memory_mb=512,
        lower=({"proposals_per_run": 50, "memory_mb": 4096}, {"proposals_per_day": 0}),
    )
    assert (limits.proposals_per_run, limits.proposals_per_day) == (50, 1)
    assert (limits.batch_seconds, limits.memory_mb) == (60, 512)
