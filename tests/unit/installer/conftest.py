"""Shared fixtures of the guided installer's unit tests (a fake machine in a sandbox)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from tests.installer_fixtures import FakeMachine, make_environment, make_session

from beatneat.installer import steps, validation
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.flows import Session


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "sandbox"
    root.mkdir()
    return root


@pytest.fixture
def machine(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> FakeMachine:
    fake = FakeMachine(sandbox)
    monkeypatch.setattr(steps, "health", fake.health)
    monkeypatch.setattr(validation, "health", fake.health)
    return fake


@pytest.fixture
def make_env(sandbox: Path, machine: FakeMachine) -> Callable[..., InstallerEnvironment]:
    def build(faults: tuple[str, ...] = ()) -> InstallerEnvironment:
        return make_environment(sandbox, machine, faults=faults)

    return build


@pytest.fixture
def session_for() -> Callable[[InstallerEnvironment], Session]:
    return lambda env: make_session(env)
