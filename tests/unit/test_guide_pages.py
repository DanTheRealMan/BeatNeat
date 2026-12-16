"""The public guide can deploy only a checked export from the reviewed repository."""

import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_guide_build_uses_a_frozen_docs_group_only() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))
    group = project["dependency-groups"]["docs"]
    assert set(group) == {"zensical==0.1.5", "markdown-it-py==4.2.0"}
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf8"))
    package = next(p for p in lock["package"] if p["name"] == "zensical")
    assert package["version"] == "0.1.5" and package["wheels"]
    assert all(w["hash"].startswith("sha256:") for w in package["wheels"])


def test_pages_is_public_only_and_has_no_write_authority_while_building() -> None:
    raw = (ROOT / ".github/workflows/pages.yml").read_text("utf8")
    workflow = yaml.safe_load(raw)
    assert workflow.get("on", workflow.get(True)) == {
        "workflow_dispatch": None,
        "push": {"tags": ["v[0-9]+.[0-9]+.[0-9]+"]},
    }
    assert set(workflow["jobs"]) == {"build", "deploy"}
    build = workflow["jobs"]["build"]
    assert build["if"] == (
        "github.event.repository.visibility == 'public' && "
        "toJSON(github.event.repository.fork) == 'false' && "
        "github.repository == 'DanTheRealMan/BeatNeat' && "
        "github.repository_id == '1498719732' && "
        "((github.event_name == 'push' && github.ref_type == 'tag' && "
        "github.event.created && !github.event.deleted) || "
        "(github.event_name == 'workflow_dispatch' && "
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)))"
    )
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in build
    checkout, python, uv, install, generate, upload = build["steps"]
    assert checkout["with"] == {"ref": "${{ github.sha }}", "persist-credentials": False}
    assert python["with"]["python-version"] == "3.12.10"
    assert uv["with"]["version"] == "0.12.1"
    assert install["run"] == "uv sync --frozen --only-group docs --python 3.12.10"
    assert generate["run"].startswith("uv run --offline --no-sync python scripts/docs_site.py ")
    assert '--output "$RUNNER_TEMP/guide"' in generate["run"]
    assert upload["uses"].startswith("actions/upload-pages-artifact@")
    assert upload["with"] == {"path": "${{ runner.temp }}/guide"}
    deploy = workflow["jobs"]["deploy"]
    assert deploy["if"] == build["if"]
    assert deploy["needs"] == "build"
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    assert deploy["environment"] == {
        "name": "github-pages",
        "url": "${{ steps.deployment.outputs.page_url }}",
    }
    (step,) = deploy["steps"]
    assert step["uses"].startswith("actions/deploy-pages@") and step["id"] == "deployment"
    assert set(step) <= {"name", "uses", "id"}
