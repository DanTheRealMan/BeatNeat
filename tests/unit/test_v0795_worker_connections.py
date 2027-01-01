"""Guard every desktop job against the thread teardown deadlock in test_v0795_worker_start."""

from __future__ import annotations

import ast
from pathlib import Path

import beatneat.ui as ui_package


def _thread_to_worker_connections(path: Path) -> list[str]:
    """``<x>.started.connect(<y>.<method>)`` (a thread starting an object's slot), and
    ``<x>.<signal>.connect(<y>.deleteLater)`` with y not x."""

    offenders: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "connect" or not node.args:
            continue
        signal = node.func.value
        if not isinstance(signal, ast.Attribute):
            continue
        sender = ast.unparse(signal.value)
        target = node.args[0]
        receiver = ast.unparse(target)
        if signal.attr == "started" and isinstance(target, ast.Attribute):
            offenders.append(f"{path.name}:{node.lineno}: {sender}.started -> {receiver}")
        elif receiver.endswith(".deleteLater") and receiver[: -len(".deleteLater")] != sender:
            offenders.append(f"{path.name}:{node.lineno}: {sender}.{signal.attr} -> {receiver}")
    return offenders


def test_no_job_connects_its_thread_to_its_worker() -> None:
    modules = sorted(Path(ui_package.__file__).resolve().parent.glob("*.py"))
    assert modules
    offenders = [line for path in modules for line in _thread_to_worker_connections(path)]
    assert not offenders, "\n".join(offenders)
