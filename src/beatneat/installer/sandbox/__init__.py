"""Files a sandboxed installer copies into ``<sandbox>/hooks`` (tests only).

``sitecustomize.py`` runs at the start of every Python the sandboxed installer starts (the hooks
folder is on ``PYTHONPATH``): it points platformdirs at the sandbox's folders on Windows (where
platformdirs asks the shell, not ``LOCALAPPDATA``) and refuses every network connection that is
not to the loopback address. ``sandbox_keyring.py`` is the fake credential store
(``PYTHON_KEYRING_BACKEND``). Neither is imported outside a sandbox.
"""
