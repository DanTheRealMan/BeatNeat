"""Plugins that propose, phase 4: the three example plugins end to end.

Each example (``examples/plugins``) is packed from its folder and signed with a test author key,
named on a reviewed list signed with a test reviewer key (both made inside the test and kept in a
fake keyring; the real keyring is never touched), installed, granted and run over a synthetic
library from ``seed_synthetic_uat``. For the two that propose, one proposal is approved one at a
time, applied to its temporary file and undone. Synthetic, invented tags only.

Engines: ``python`` runs the installed package's reviewed source through the app's own frame
session (``tests/plugin_native.py``), always; ``wasm`` builds each example's component with the
pinned componentize-py and runs it in WebAssembly (``WasmRuntime``) when the tool is installed
(``BEATNEAT_PLUGIN_TOOLS``, ``scripts/plugin_author_tools.py``) with the plugins add-on.

No test contacts the real catalogue: the broker's only transport is a fake, and making a real
one fails the test.
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess  # nosec B404 # the pinned componentize-py, fixed arguments, no shell
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TALB, TCOM, TDRC, TIT2, TPE1, TPE2, TPUB, TRCK
from tests.plugin_fixtures import COMPONENT
from tests.plugin_native import NativeRuntime

from beatneat.application import plugin_broker
from beatneat.application.plugin_author import pack
from beatneat.application.plugin_runs import PluginRun, read_outputs
from beatneat.application.plugin_service import PluginService
from beatneat.application.plugin_signing import SigningKeys
from beatneat.application.plugin_trust import TrustAuthority
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.db.plugin_repository import PluginRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.providers.http import HttpRequest, HttpResponse

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "plugins"
MODULES = {
    "library-catalogue-source": "library_catalogue_source",
    "capital-letters-check": "capital_letters_check",
    "credits-index": "credits_index",
}
CATALOGUE = "services.dnb.de"
MARC = "http://www.loc.gov/MARC21/slim"
TOOLS = os.environ.get("BEATNEAT_PLUGIN_TOOLS")


def _tool() -> Path | None:
    if not TOOLS:
        return None
    from scripts.plugin_author_tools import tool

    path = tool(Path(TOOLS))
    return path if path.is_file() else None


def _wasm_ready() -> bool:
    from beatneat.application.plugin_wasm import wasmtime_module

    return _tool() is not None and wasmtime_module() is not None


ENGINES = [
    "python",
    pytest.param(
        "wasm",
        marks=pytest.mark.skipif(
            not _wasm_ready(),
            reason="the pinned componentize-py (BEATNEAT_PLUGIN_TOOLS) and the plugins "
            "add-on build and run the components",
        ),
    ),
]


class FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.values.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.values[(service_name, username)] = password


@dataclass
class FakeCatalogue:
    """The broker's only transport: answers by a function of the request (TEST ONLY)."""

    answer: Callable[[HttpRequest], HttpResponse]
    requests: list[str] = field(default_factory=list)

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request.url)
        return self.answer(request)


def marc_record(identifier: str, title: str, creator: str, year: str, tracks: int) -> str:
    titles = "".join(
        f'<subfield code="t">Invented Track {number}</subfield>' for number in range(1, tracks + 1)
    )
    return (
        f'<record><recordData><record xmlns="{MARC}">'
        f'<controlfield tag="001">{identifier}</controlfield>'
        f'<datafield tag="100" ind1="1" ind2=" "><subfield code="a">{creator}</subfield>'
        "</datafield>"
        f'<datafield tag="245" ind1="1" ind2="0"><subfield code="a">{title} /</subfield>'
        "</datafield>"
        '<datafield tag="264" ind1=" " ind2="1"><subfield code="b">Invented Label,</subfield>'
        f'<subfield code="c">[{year}]</subfield></datafield>'
        f'<datafield tag="505" ind1="0" ind2="0">{titles}</datafield>'
        "</record></recordData></record>"
    )


def sru_answer(*records: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<searchRetrieveResponse xmlns="http://www.loc.gov/zing/srw/">'
        f"<numberOfRecords>{len(records)}</numberOfRecords><records>{''.join(records)}</records>"
        "</searchRetrieveResponse>"
    ).encode()


def xml(body: bytes, status: int = 200, final_url: str | None = None) -> HttpResponse:
    return HttpResponse(status, {"content-type": "application/xml"}, body, final_url)


@pytest.fixture(scope="module")
def components(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    """Each example's component, built by the pinned componentize-py (the ``wasm`` engine)."""

    tool = _tool()
    if tool is None:
        return {}
    from scripts.plugin_author_tools import build_command

    folder = tmp_path_factory.mktemp("components")
    built: dict[str, bytes] = {}
    for name in MODULES:
        output = folder / f"{name}.wasm"
        command = build_command(Path(cast(str, TOOLS)), EXAMPLES / name / "src", "app", output)
        subprocess.run(command, check=True, capture_output=True, timeout=600)  # nosec B603
        built[name] = output.read_bytes()
    return built


@dataclass
class Library:
    service: AutomationService
    plugins: PluginService
    media: Path
    runs: Path
    engine: str
    trust: TrustAuthority
    packages: dict[str, Path]

    def runtime(self, name: str) -> Any:
        if self.engine == "python":
            return NativeRuntime(MODULES[name])
        from beatneat.application.plugin_wasm import WasmRuntime

        return WasmRuntime(allow_single_layer=True)

    def install(self, name: str, grants: list[str] | None = None) -> dict[str, Any]:
        package = self.packages[name]
        preview = self.plugins.preview_install(package, grants=grants, origin="desktop")
        self.plugins.execute_install(
            package, grants=grants, confirmation_id=preview["confirmation_id"], origin="desktop"
        )
        return preview

    def grant(self, name: str, grants: list[str]) -> None:
        preview = self.plugins.preview_permissions(name, grants, origin="desktop")
        self.plugins.set_permissions(
            name, grants, confirmation_id=preview["confirmation_id"], origin="desktop"
        )

    def run(
        self,
        name: str,
        contribution: str,
        paths: list[Path],
        run_id: str,
        *,
        transport: Any = None,
        **arguments: Any,
    ) -> dict[str, Any]:
        runner = PluginRun(
            self.service.session_factory,
            plugin_id=name,
            contribution=contribution,
            runtime=self.runtime(name),
            settings=self.service._settings,
            output_folder=self.runs,
            trust=self.trust,
            transport=transport or FakeCatalogue(lambda request: xml(b"", 404)),
        )
        return runner.run(paths, run_id=run_id, **arguments)

    def waiting(self, provider: str) -> dict[str, Any]:
        """The waiting proposals of one plugin, by file name."""

        with self.service.session_factory() as session:
            queue = IdentificationReviewRepository(session).list_full_queue()
        return {Path(item.path).name: item for item in queue if item.provider == provider}

    def journal(self, name: str) -> list[dict[str, Any]]:
        return list(self.plugins.journal(plugin_id=name, limit=500)["entries"])

    def apply_and_undo(self, path: Path, candidate_id: str, check: Callable[[], None]) -> None:
        """Approve one proposal by hand, Apply it to its file, check it, Undo it."""

        service = self.service
        service.approve(path, candidate_id)
        preview = service.preview_review_apply(path, candidate_id, path_update_mode="keep_current")
        receipt = service.execute_review_apply(
            path,
            candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            path_update_mode="keep_current",
        )
        check()
        undo = service.undo_review_apply(str(receipt["operation_id"]))
        assert undo["parent_receipt"]["operation_id"] == receipt["operation_id"]


@pytest.fixture
def no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    class Refused:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise AssertionError("a test made a real network transport")

    monkeypatch.setattr(plugin_broker, "UrllibTransport", Refused)


@contextmanager
def _library(
    tmp_path: Path, engine: str, components: dict[str, bytes], name: str
) -> Iterator[Library]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    keys = SigningKeys(FakeKeyring())
    author = keys.create("author")
    reviewer = keys.create("reviewer")
    packages = tmp_path / "packages"
    built: dict[str, Path] = {}
    for example in MODULES:
        component = components.get(example, COMPONENT) if engine == "wasm" else COMPONENT
        path = packages / f"{example}-1.0.0.mp3cplugin"
        pack(EXAMPLES / example, component, path, lambda data: keys.signature("author", data))
        built[example] = path
    signed = tmp_path / "reviewed"
    from beatneat.application.plugin_signing import preview_list

    dated = {"sequence": 1, "issued": "2026-11-27"}
    authors = {author.key_id: author.public_key}
    preview = preview_list(list(built.values()), author_keys=authors, **dated)
    keys.sign_list(
        list(built.values()),
        author_keys=authors,
        confirmation_id=preview["confirmation_id"],
        output=signed,
        **dated,
    )
    data = (signed / "reviewed.json").read_bytes()
    signature = (signed / "reviewed.json.sig").read_bytes()
    trust = TrustAuthority(
        keys={reviewer.key_id: reviewer.public_key}, source=lambda: (data, signature)
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        service.update_settings({"plugins_allowed": "reviewed"})
        service.plugin_trust = trust
        plugins = PluginService(
            service.session_factory,
            settings=service._settings,
            data_dir=service.paths.data_dir,
            trust=trust,
        )
        yield Library(
            service,
            plugins,
            seeded.media_directory,
            tmp_path / "runs",
            engine,
            trust,
            built,
        )
    finally:
        service.close()


def _write(path: Path, source: Path, **tags: str) -> Path:
    shutil.copyfile(source, path)
    frames: dict[str, Any] = {
        "title": TIT2,
        "artist": TPE1,
        "album_artist": TPE2,
        "album": TALB,
        "track": TRCK,
        "composer": TCOM,
        "publisher": TPUB,
        "date": TDRC,
    }
    id3 = ID3(path)
    id3.delall("TDRC")
    for name, value in tags.items():
        id3.add(frames[name](encoding=3, text=[value]))
    id3.save(path, v2_version=3)
    return path


@pytest.mark.parametrize("engine", ENGINES)
def test_capital_letters_check_proposes_readable_titles_that_apply_and_undo(
    tmp_path: Path, engine: str, components: dict[str, bytes], no_real_network: None
) -> None:
    with _library(tmp_path, engine, components, "capitals") as library:
        source = next(library.media.glob("*.mp3"))
        folder = library.media / "Invented Artist" / "Quiet Harbour"
        folder.mkdir(parents=True)
        album = {"artist": "Invented Artist", "album": "Quiet Harbour"}
        tracks = [
            _write(folder / "01.mp3", source, title="THE LONG ROAD HOME", track="1/3", **album),
            _write(
                folder / "02.mp3", source, title="notes from a quiet harbour", track="2/3", **album
            ),
            _write(folder / "03.mp3", source, title="A Proper Title", track="3/3", **album),
        ]
        library.service.scan(selected_files=tracks)
        preview = library.install("capital-letters-check")
        assert [line["grant"] for line in preview["permissions"]] == [
            "library_metadata:tags",
            "propose_tags:title",
            "propose_tags:album",
        ]
        result = library.run("capital-letters-check", "capitals", tracks, "caps-1")
        assert result["status"] == "completed", result
        assert result["failed_batches"] == []
        assert result["proposals_recorded"] == 2
        waiting = library.waiting("plugin:capital-letters-check")
        assert {name: item.proposed_title for name, item in waiting.items()} == {
            "01.mp3": "The Long Road Home",
            "02.mp3": "Notes from a Quiet Harbour",
        }
        assert waiting["01.mp3"].reason.startswith("From a plugin · Capital Letters Check 1.0.0")
        library.apply_and_undo(
            tracks[0],
            waiting["01.mp3"].top_candidate_id,
            lambda: _assert_title(tracks[0], "The Long Road Home"),
        )
        _assert_title(tracks[0], "THE LONG ROAD HOME")
        assert "proposals_recorded" in {
            entry["event"] for entry in library.journal("capital-letters-check")
        }


def _assert_title(path: Path, title: str) -> None:
    assert inspect_mp3(path).metadata.title == title


def _catalogue_tracks(library: Library) -> list[Path]:
    source = next(library.media.glob("*.mp3"))
    folder = library.media / "Oda Vale" / "Harbour Lights"
    folder.mkdir(parents=True)
    tracks = []
    for number in (1, 2, 3):
        path = _write(
            folder / f"0{number}.mp3",
            source,
            title=f"Invented Track {number}",
            artist="Oda Vale",
            album_artist="Oda Vale",
            album="Harbour Lights",
            track=f"{number}/3",
        )
        tracks.append(path)
    library.service.scan(selected_files=tracks)
    return tracks


@pytest.mark.parametrize("engine", ENGINES)
def test_library_catalogue_source_dates_an_album_only_with_one_exact_record(
    tmp_path: Path, engine: str, components: dict[str, bytes], no_real_network: None
) -> None:
    with _library(tmp_path, engine, components, "catalogue") as library:
        tracks = _catalogue_tracks(library)
        name = "library-catalogue-source"
        preview = library.install(name)
        # The network permission starts unticked: the preview lists it, not granted.
        network = [line for line in preview["permissions"] if line["grant"].startswith("network")]
        assert [(line["grant"], line["granted"]) for line in network] == [
            (f"network:{CATALOGUE}", False)
        ]
        one = FakeCatalogue(
            lambda request: xml(
                sru_answer(marc_record("1001", "Harbour Lights", "Vale, Oda", "2031", 3))
            )
        )
        result = library.run(name, "catalogue", tracks, "cat-offline", transport=one)
        assert (result["status"], result["proposals_recorded"], result["evidence"]) == (
            "completed",
            0,
            0,
        )
        assert one.requests == []  # without the grant nothing is asked
        library.grant(name, ["library_metadata:tags", f"network:{CATALOGUE}", "propose_tags:date"])
        # Failures are no evidence, never a conflict.
        too_big = b"<x>" + b"a" * (5 * 1024 * 1024) + b"</x>"
        elsewhere = "https://elsewhere.example.test/sru"
        for run_id, transport in (
            ("cat-429", FakeCatalogue(lambda request: xml(b"", 429))),
            ("cat-empty", FakeCatalogue(lambda request: xml(sru_answer()))),
            ("cat-broken", FakeCatalogue(lambda request: xml(b"<searchRetrieveResponse"))),
            ("cat-big", FakeCatalogue(lambda request: xml(too_big))),
            ("cat-redirect", FakeCatalogue(lambda request: xml(sru_answer(), 200, elsewhere))),
            ("cat-slow", FakeCatalogue(_timed_out)),
        ):
            result = library.run(
                name, "catalogue", tracks, run_id, transport=transport, options={"remember": False}
            )
            assert result["status"] == "completed", (run_id, result)
            assert (result["proposals_recorded"], result["evidence"], result["findings"]) == (
                0,
                0,
                0,
            ), run_id
            assert len(transport.requests) == 1, run_id
            assert all(
                url.startswith(f"https://{CATALOGUE}/sru/dnb?") for url in transport.requests
            )
        refused = [
            entry["details"]
            for entry in library.journal(name)
            if entry["event"] == "request_refused"
        ]
        hosts = {item.get("host") for item in refused}
        assert "elsewhere.example.test" in hosts
        assert any("larger than 5 MB" in item.get("reason", "") for item in refused)
        assert not library.waiting(f"plugin:{name}")
        # One exact record: evidence for each track and the year for the tracks without a date.
        result = library.run(name, "catalogue", tracks, "cat-1", transport=one)
        assert (result["proposals_recorded"], result["evidence"]) == (3, 3), result
        evidence = read_outputs(Path(result["outputs"]))
        assert {Path(line["path"]).name for line in evidence} == {"01.mp3", "02.mp3", "03.mp3"}
        assert all(line["kind"] == "evidence" for line in evidence)
        assert all(line["url"].startswith(f"https://{CATALOGUE}/") for line in evidence)
        waiting = library.waiting(f"plugin:{name}")
        assert {item.proposed_date for item in waiting.values()} == {"2031"}
        library.apply_and_undo(
            tracks[1],
            waiting["02.mp3"].top_candidate_id,
            lambda: _assert_date(tracks[1], "2031"),
        )
        _assert_date(tracks[1], None)
        # Two records that match is not one: nothing more is proposed.
        two = FakeCatalogue(
            lambda request: xml(
                sru_answer(
                    marc_record("1001", "Harbour Lights", "Vale, Oda", "2031", 3),
                    marc_record("1002", "Harbour Lights", "Oda Vale", "2033", 3),
                )
            )
        )
        result = library.run(
            name, "catalogue", tracks, "cat-2", transport=two, options={"remember": False}
        )
        assert (result["proposals_recorded"], result["evidence"]) == (0, 0)


def _timed_out(request: HttpRequest) -> HttpResponse:
    raise TimeoutError("the catalogue did not answer in time")


def _assert_date(path: Path, date: str | None) -> None:
    found = inspect_mp3(path).metadata.date
    assert (str(found)[:4] if found else None) == date


@pytest.mark.parametrize("engine", ENGINES)
def test_credits_index_writes_its_report_through_the_host_and_continues_where_it_paused(
    tmp_path: Path, engine: str, components: dict[str, bytes], no_real_network: None
) -> None:
    with _library(tmp_path, engine, components, "credits") as library:
        source = next(library.media.glob("*.mp3"))
        folder = library.media / "Credits"
        folder.mkdir()
        tracks = []
        for number in range(1, 61):  # two batches of 50 and 10
            tags = {
                "title": f"Invented Piece {number}",
                "artist": f"Invented Band {number % 4}",
                "album": f"Invented Album {number % 6}",
                "date": str(2030 + number % 5),
            }
            if number % 10:
                tags["composer"] = f"Composer {number % 3:02d}"
            if number % 2:
                tags["publisher"] = "=Invented Label"
            tracks.append(_write(folder / f"{number:02d}.mp3", source, **tags))
        library.service.scan(selected_files=tracks)
        library.install("credits-index")
        whole = library.run("credits-index", "credits", tracks, "credits-whole")
        assert whole["status"] == "completed", whole
        assert whole["batches"] == {"done": 2, "total": 2}
        report = whole["report"]
        assert report["csv"] and report["json"]
        with Path(report["csv"]).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows[0] == report["columns"] and len(report["columns"]) <= 30
        # The host writes the CSV: a cell a spreadsheet would run is text.
        assert any(row and row[1] == "'=Invented Label" for row in rows[1:])
        assert b"\r\n" not in Path(report["csv"]).read_bytes()
        written = [
            entry
            for entry in library.journal("credits-index")
            if entry["event"] == "report_written"
        ]
        assert written and written[0]["details"]["files"] == ["credits.csv", "credits.json"]
        # Paused after the first batch and continued, the table is the same (the place is saved
        # when the run starts, then after each batch).
        saved: list[dict[str, Any]] = []
        paused = library.run(
            "credits-index",
            "credits",
            tracks,
            "credits-paused",
            should_pause=lambda: len(saved) == 2,
            save_checkpoint=saved.append,
        )
        assert paused["status"] == "paused" and paused["batches"]["done"] == 1
        continued = library.run(
            "credits-index", "credits", tracks, "credits-paused", checkpoint=paused["checkpoint"]
        )
        assert continued["status"] == "completed"
        assert continued["batches"] == {"done": 2, "total": 2}
        assert Path(continued["report"]["csv"]).read_bytes() == Path(report["csv"]).read_bytes()
        # A report proposes nothing.
        assert not library.waiting("plugin:credits-index")
        with library.service.session_factory() as session:
            plugin = PluginRepository(session).get("credits-index")
        assert plugin is not None and plugin.state == "enabled"
