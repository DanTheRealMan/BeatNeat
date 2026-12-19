"""No test can reach the credential store of the computer it runs on."""

from __future__ import annotations

import os
import subprocess
import sys

import keyring
from tests.memory_keyring import MemoryKeyring


def test_each_test_gets_its_own_empty_store_in_memory() -> None:
    store = keyring.get_keyring()
    assert type(store) is MemoryKeyring
    assert store.entries == {}
    keyring.set_password("beatneat", "left-behind", "synthetic")


def test_nothing_from_another_test_is_left_in_it() -> None:
    assert keyring.get_password("beatneat", "left-behind") is None


def test_a_program_started_by_a_test_gets_an_empty_store_too() -> None:
    assert os.environ["PYTHON_KEYRING_BACKEND"] == "keyring.backends.null.Keyring"
    code = (
        "import keyring; store = keyring.get_keyring(); "
        "print(type(store).__module__, type(store).__name__)"
    )
    answer = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    assert answer.stdout.split() == ["keyring.backends.null", "Keyring"]
