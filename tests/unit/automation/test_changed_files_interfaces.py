"""A file comparison is opt-in, including after a server restart."""

import json
from threading import Event

import pytest
from fastapi.testclient import TestClient
from tests.unit.automation.test_changed_files import song
from tests.unit.automation.test_v0751_interrupted_apply_interfaces import _mcp_call

from beatneat.application import comparison_reader
from beatneat.automation.api import create_api_app
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import main
from beatneat.platform_paths import AppPaths

OP = "library.changed_files."


@pytest.mark.allow_loopback
def test_all_interfaces_use_the_same_read_only_library_files(tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    service.paths.data_dir.joinpath("Music").mkdir()
    path = song(service)
    prior = path.read_bytes()
    try:
        expected = service.invoke(OP + "preview", {})
        assert expected["total"] == 1
        caps = {item.name: item for item in _CAPABILITIES}
        for action in ("preview", "run", "results"):
            cap = caps[OP + action]
            assert cap.mutates_database == (action == "run") and not cap.mutates_media
        api = "/v1/library/changed-files/"
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            assert client.post(api + "run", json={}).status_code in (401, 403)
            for bad in (
                {"speed": "unknown"},
                {"hours": True},
                {"remember": "yes"},
                {"paths": []},
            ):
                assert client.post(api + "run", headers=headers, json=bad).status_code == 422
                with pytest.raises(ValueError):
                    service.invoke(OP + "run", bad)
            assert client.post(api + "preview", headers=headers, json={}).json() == expected
            scope = {"paths": [str(path)]}
            assert client.post(api + "preview", headers=headers, json=scope).json() == expected
            result = client.post(
                api + "run", headers=headers, json={**scope, "remember": True}
            ).json()
            assert result["counts"] == {"remembered": 1}
            rows = client.post(api + "results", headers=headers, json={"limit": 1}).json()
        assert rows["items"][0]["result"] == "Remembered for next time"
        assert _mcp_call(service, "library_changed_files_results", scope) == rows
        assert _mcp_call(service, "library_changed_files_preview", {})["whole"] == 1
        assert (
            _mcp_call(service, "library_changed_files_results", {"outcome": "everything"}) == rows
        )
        assert _mcp_call(service, "library_changed_files_run", {})["counts"] == {"same": 1}
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    for action in ("preview", "run", "results"):
        assert main(["automation", "call", OP + action, "--input", "{}"]) == 0
        answer = json.loads(capsys.readouterr().out)
        if action == "preview":
            assert answer["whole"] == 1
        elif action == "run":
            assert answer["counts"] == {"same": 1}
        else:
            assert answer["items"][0]["result"] == "The file matches"
    assert path.read_bytes() == prior


@pytest.mark.parametrize("control", ["pause", "drain", "session_limit"])
def test_pause_reopen_continue_and_no_automatic_resume(tmp_path, monkeypatch, control):
    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    service.operation_runs.serve()
    service.paths.data_dir.joinpath("Music").mkdir()
    for i in range(3):
        song(service, f"track{i}.mp3")
    reached = Event()
    release = Event()
    calls = []
    original = comparison_reader.read_file

    def block_second(path, audio, pace):
        calls.append(path.name)
        if len(calls) == 2:
            reached.set()
            release.wait(10)
        return original(path, audio, pace)

    monkeypatch.setattr(comparison_reader, "read_file", block_second)
    options = {"remember": True}
    if control == "session_limit":
        options["hours"] = 0.00025
    try:
        run = service.submit_operation_run(OP + "run", options)["run_id"]
        assert reached.wait(5)
        progress = service.get_operation_run(run)["progress"]
        assert progress["percent"] in (33, 33.3, 33.33)
        assert progress["position"]["bytes_read"] == 5
        assert progress["position"]["bytes_per_second"] > 0
        assert progress["position"]["bytes_total"] == 15
        assert progress["eta_seconds"] is not None
        if control == "drain":
            service.operation_runs.stop_all_for_drain()
        elif control == "pause":
            service.pause_operation_run(run)
        service.operation_runs.wait(run, 5)
        release.set()
        paused = service.get_operation_run(run)
        assert paused["status"] == "paused"
        assert paused["result"]["processed"] == 1
        if control == "session_limit":
            assert paused["stop_reason"] == control
        service.close()
        service = AutomationService.open(paths)
        monkeypatch.setattr(service.operation_runs, "_writes_accepted", lambda: True)
        monkeypatch.setattr(service.operation_runs, "_resume_policy", lambda: "automatic")
        assert service.operation_runs.resume_drained_runs()["resumed"] == []
        assert service.get_operation_run(run)["status"] == "paused"
        assert len(calls) == 2
        with pytest.raises(ValueError):
            service.resume_operation_run(run, arguments={"remember": False})
        continued = service.resume_operation_run(run)["run_id"]
        service.operation_runs.wait(continued, 10)
        final = service.get_operation_run(continued)
        assert final["status"] == "completed"
        assert final["result"]["counts"] == {"remembered": 3}
        assert calls == ["track0.mp3", "track1.mp3", "track1.mp3", "track2.mp3"]
    finally:
        release.set()
        service.close()


@pytest.mark.allow_loopback
def test_filter_and_selected_agreements_over_api_mcp_and_cli(tmp_path, monkeypatch, capsys):
    from tests.unit.automation.test_changed_files import replace

    paths = AppPaths.from_base(tmp_path)
    service = AutomationService.open(paths)
    service.paths.data_dir.joinpath("Music").mkdir()
    path = song(service)
    other = song(service, "other.mp3")
    try:
        service.invoke(OP + "run", {"remember": True})
        path.write_bytes(b"musicTAG" + bytes(125))
        replace(other, b"other")
        service.invoke(OP + "run", {})
        api = "/v1/library/changed-files/"
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            args = {"use_filter": "everything"}
            preview = client.post(api + "preview", headers=headers, json=args).json()
            assert preview["use_count"] == 1
            assert _mcp_call(service, "library_changed_files_preview", args)["use_count"] == 1
            assert _mcp_call(
                service, "library_changed_files_run", {"accept": preview["use_present"]}
            )["counts"] == {"accepted": 1}
            (finding,) = service.invoke(OP + "results", {"outcome": "needs_look"})["items"]
            choice = {"selected": [finding["accept"]]}
            assert client.post(api + "run", headers=headers, json=choice).status_code == 400
            assert client.post(
                api + "run", headers=headers, json={**choice, "give_up": True}
            ).json()["counts"] == {"accepted": 1}
            replace(other, b"again")
            service.invoke(OP + "run", {})
            (finding,) = service.invoke(OP + "results", {"outcome": "needs_look"})["items"]
            assert _mcp_call(
                service,
                "library_changed_files_run",
                {"selected": [finding["accept"]], "give_up": True},
            )["counts"] == {"accepted": 1}
            path.write_bytes(b"music")
            service.invoke(OP + "run", {})
    finally:
        service.close()
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    def cli(op, args):
        assert main(["automation", "call", OP + op, "--input", json.dumps(args)]) == 0
        return json.loads(capsys.readouterr().out)

    preview = cli("preview", {"use_filter": "saved_since"})
    assert preview["use_count"] == 1
    assert cli("run", {"accept": preview["use_present"]})["counts"] == {"accepted": 1}
    assert path.read_bytes() == b"music" and other.read_bytes() == b"again"
