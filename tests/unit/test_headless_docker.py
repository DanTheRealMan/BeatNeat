"""Static checks for the headless packaging. They need no Docker daemon."""

import hashlib
from pathlib import Path
from re import fullmatch
from typing import Any

import pytest
import yaml
from scripts import stage_headless_docker

_ROOT = Path(__file__).resolve().parents[2]
_DOCKER = _ROOT / "packaging" / "docker"


def test_dockerfile_uses_one_pinned_official_base_and_offline_install() -> None:
    dockerfile = (_DOCKER / "Dockerfile").read_text(encoding="utf-8")
    lines = dockerfile.splitlines()
    bases = [line for line in lines if line.startswith("FROM ")]
    assert len(bases) == 2
    assert fullmatch(r"FROM python:3\.12-slim@sha256:[0-9a-f]{64} AS dependencies", bases[0])
    assert bases[1] == bases[0].removesuffix(" AS dependencies")
    assert not any(line.startswith(("ADD ", "EXPOSE ", "VOLUME ")) for line in lines)
    assert not any(line.startswith("# syntax=") for line in lines)
    assert all(line.startswith("RUN --network=none ") for line in lines if line.startswith("RUN "))
    assert "--offline --no-index --no-build" in dockerfile
    assert "--require-hashes" in dockerfile
    assert "MP3_CLEANER_" not in dockerfile
    assert 'ARG BEATNEAT_ADDONS=""' in lines
    assert 'test "${BEATNEAT_ADDONS}" = "$(cat /inputs/addon-selection.txt)"' in dockerfile
    install = dockerfile.index("uv pip install")
    copy = dockerfile.index("COPY --from=dependencies")
    normalize = dockerfile.index("touch -m -t 200001010000.00")
    stamp = dockerfile.index("/opt/beatneat/bin/python -I -m beatneat.installation_stamp")
    assert "/opt/mp3-cleaner" not in dockerfile
    assert "BEATNEAT_CONTAINER_PROFILE=headless" in dockerfile
    shared = dockerfile.index('chmod 0644 "$package_root/_installation_stamp.json"')
    assert install < copy < normalize < stamp < shared < dockerfile.index("USER 10001:10001")
    assert 'ENTRYPOINT ["beatneat", "automation"]' in lines
    assert "USER 10001:10001" in lines
    assert lines.index("USER 10001:10001") < next(
        index for index, line in enumerate(lines) if line.startswith("ENTRYPOINT ")
    )
    patterns = (_DOCKER / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert patterns[0] == "**"
    assert set(patterns[1:]) == {
        "!Dockerfile",
        "!Dockerfile.dockerignore",
        "!uv",
        "!requirements.txt",
        "!addon-selection.txt",
        "!application/",
        "!application/*.whl",
        "!wheelhouse/",
        "!wheelhouse/*.whl",
    }


def test_compose_preserves_the_local_bind_and_read_only_library() -> None:
    compose = yaml.safe_load((_DOCKER / "compose.yaml").read_text(encoding="utf-8"))
    service = compose["services"]["cleaner"]
    assert service["image"] == "beatneat-headless:local"
    assert service["pull_policy"] == "never"
    assert service["user"] == "10001:10001"
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["command"] == ["api", "--host", "127.0.0.1", "--port", "18765"]
    assert "ports" not in service and "network_mode" not in service
    assert "build" not in service and "environment" not in service
    assert {volume["target"] for volume in service["volumes"]} == {
        "/var/lib/mp3-cleaner",
        "/library",
        "/recovery",
    }
    state, media, recovery = service["volumes"]
    assert state["type"] == recovery["type"] == "volume"
    assert state["source"] != recovery["source"]
    assert media["type"] == "bind" and media["read_only"] is True
    assert media["source"].startswith("${BEATNEAT_LIBRARY_DIR:?")
    assert media["bind"] == {"create_host_path": False}
    override = yaml.safe_load((_DOCKER / "compose.host-loopback.yaml").read_text(encoding="utf-8"))
    assert override == {"services": {"cleaner": {"network_mode": "host"}}}


def test_docker_smoke_workflow_runs_manually_from_staged_inputs() -> None:
    workflows = _ROOT / ".github" / "workflows"
    workflow = workflows / "docker-headless-smoke.yml"
    assert not (workflows / f"{workflow.name}.disabled").exists()
    document = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    # YAML 1.1 reads "on" as a boolean. GitHub uses the YAML 1.2 key.
    assert document[True] == {"workflow_dispatch": None}
    assert document["permissions"] == {"contents": "read"}
    job = document["jobs"]["docker-headless-smoke"]
    assert "github.event.repository.visibility == 'private'" in job["if"]
    assert job["runs-on"] == ["self-hosted", "Linux", "X64", "docker-headless-smoke"]
    assert job["timeout-minutes"] <= 20
    assert {step["uses"].split("@")[0] for step in job["steps"] if "uses" in step} == {
        "actions/checkout"
    }
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert '[[ "$GITHUB_SHA" == "$STAGED_SOURCE_SHA" ]]' in commands
    assert "unix:///run/mp3-cleaner-headless-smoke/docker.sock" in commands
    assert "oci-layout://" in commands and "--build-context" in commands
    assert "sha256sum --check --status" in commands
    assert "--pull=false --network=none" in commands
    assert "--pull never --network none --read-only" in commands
    assert "scripts/smoke_headless_docker.py" in commands
    assert not any(command in commands for command in ("docker push", "docker pull", "--publish"))


def _artifacts(root: Path) -> dict[str, Any]:
    binary = root / "uv"
    binary.write_bytes(b"synthetic uv artifact")
    project = root / "beatneat-0.0.0-py3-none-any.whl"
    project.write_bytes(b"synthetic application wheel artifact")
    wheelhouse = root / "wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / "sample-1.0-py3-none-any.whl").write_bytes(b"synthetic dependency artifact")
    return {
        "uv_binary": binary,
        "uv_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "app_wheel": project,
        "app_sha256": hashlib.sha256(project.read_bytes()).hexdigest(),
        "wheelhouse": wheelhouse,
    }


@pytest.mark.parametrize("addons", ["", "audio-analysis,mood"])
def test_staging_exports_locked_requirements_and_copies_only_declared_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, addons: str
) -> None:
    artifacts = _artifacts(tmp_path)
    context = tmp_path / "build-context"

    def fake_export(command: list[str], **kwargs: Any) -> None:
        assert command[:2] == ["uv", "export"]
        assert {"--locked", "--offline", "--no-config", "--no-emit-project"} <= set(command)
        assert [
            command[index + 1] for index, value in enumerate(command) if value == "--extra"
        ] == (addons.split(",") if addons else [])
        assert kwargs["cwd"] == _ROOT and kwargs["check"] is True
        assert kwargs["env"]["UV_NO_ENV_FILE"] == "1"
        Path(command[-1]).write_text("fixture==1.0 --hash=sha256:fixture", encoding="utf-8")

    monkeypatch.setattr(stage_headless_docker.subprocess, "run", fake_export)
    stage_headless_docker.stage_context(context, addons=addons, **artifacts)
    assert {
        path.relative_to(context).as_posix() for path in context.rglob("*") if path.is_file()
    } == {
        "Dockerfile",
        "Dockerfile.dockerignore",
        "uv",
        "application/beatneat-0.0.0-py3-none-any.whl",
        "wheelhouse/sample-1.0-py3-none-any.whl",
        "requirements.txt",
        "addon-selection.txt",
    }
    assert (context / "addon-selection.txt").read_text(encoding="ascii").strip() == addons
    assert (context / "uv").read_bytes() == b"synthetic uv artifact"


@pytest.mark.parametrize(
    "problem", ["digest", "non-wheel", "existing", "unknown-addon", "repeat-addon"]
)
def test_staging_refuses_unsafe_input_before_running_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    monkeypatch.setattr(
        stage_headless_docker.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("ran uv")
    )
    artifacts = _artifacts(tmp_path)
    context = tmp_path / "build-context"
    if problem == "digest":
        artifacts["app_wheel"].write_bytes(b"changed artifact")
    elif problem == "non-wheel":
        (artifacts["wheelhouse"] / "junk.txt").write_text("fixture", encoding="utf-8")
    elif problem == "unknown-addon":
        artifacts["addons"] = "audio-analysis,unknown"
    elif problem == "repeat-addon":
        artifacts["addons"] = "mood,mood"
    else:
        context.mkdir()
        (context / "sentinel.txt").write_text("fixture", encoding="utf-8")
    with pytest.raises(ValueError):
        stage_headless_docker.stage_context(context, **artifacts)
    if problem == "existing":
        assert {path.name for path in context.iterdir()} == {"sentinel.txt"}
    else:
        assert not context.exists()
