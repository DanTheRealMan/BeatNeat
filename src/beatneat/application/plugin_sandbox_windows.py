"""The Windows layer: an AppContainer, a job object and a private copy of the program.

Through ctypes (kernel32, userenv and advapi32), no dependency:

* **an AppContainer with no capabilities, one per plugin.** Each plugin's profile (a per-user
  operating-system object, ``MP3Cleaner.PluginHost.<16 hex digits of its id's SHA-256>``) is
  created on its first start and kept; its SID is what that plugin's child runs as, so two
  plugins never share an AppContainer, its private storage or its rights. Without capabilities
  the child has no network and no loopback, and it can read only what grants its SID access.
* **a private copy of the program** (the runtime folder): the Python interpreter, the standard
  library modules the plugin host imports, wasmtime and ``plugin_host``, copied once into the
  app's data folder; each plugin's SID gets read and execute on it, nothing more. Nothing else
  on the computer grants it anything, so the child cannot read the database, the library or the
  user's folders. The folder is rebuilt when Python, wasmtime or the host changes. Before a
  folder is used again it is checked (:func:`verify_runtime`): every file against the list of
  sizes and SHA-256 digests written when it was built (``ready.json`` alone never counts), no
  file more, and an ACL that grants no AppContainer the right to change anything. A folder that
  fails is set aside (renamed, never deleted) and built again.
* **a job object**: one process, the memory cap (the plugin's plus the host's own overhead), a
  hard CPU rate cap, below-normal priority, no desktop or clipboard access, and the child dies
  with the job (``KILL_ON_JOB_CLOSE``).
* **a clean start**: an environment holding only ``SYSTEMROOT``, the processor's architecture and
  the AppContainer's own ``LOCALAPPDATA``, ``TEMP`` and ``TMP``, the two pipes as standard input
  and output and the only inherited handles (``PROC_THREAD_ATTRIBUTE_HANDLE_LIST``), no console
  or window, and child processes refused (``PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY``).

The child checks its own token (``TokenIsAppContainer``) and job, and the app refuses to go on
unless both hold.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import secrets
import shutil
import subprocess  # nosec B404 # the discovery runs our own Python with fixed arguments
import sys
from collections.abc import Iterable, Mapping, Sequence
from ctypes import wintypes
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final

# The guided uninstaller still lists and removes profiles after the app's
# environment is gone. Only building and launching a host needs its packages.
if TYPE_CHECKING:
    from beatneat.application.plugin_process import OsLayer
    from beatneat.application.plugin_runtime import RuntimeLimits

# The prefix of every plugin's profile name (each plugin's own: ``plugin_profile``).
PROFILE_NAME: Final = "MP3Cleaner.PluginHost"
PROFILE_DISPLAY: Final = "BeatNeat plugin host"
PROFILE_DESCRIPTION: Final = "Runs BeatNeat plugins with no network and no access to files."
HOST_FILES: Final = ("child.py", "component.py", "engine.py", "wire.py")
READY_NAME: Final = "ready.json"
# The child's whole environment. Windows points LOCALAPPDATA, TEMP and TMP at the AppContainer's
# own folder (it refuses to start one without them); wasmtime reads the processor's
# architecture; nothing else is passed.
CHILD_ENVIRONMENT: Final = (
    "SYSTEMROOT",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PROCESSOR_ARCHITECTURE",
)
# What the host imports. ``platform`` falls back to ``subprocess`` in the AppContainer (WMI is
# out of reach there), so both are listed though the discovery outside never needs them.
HOST_MODULES: Final = (
    "platform",
    "subprocess",
    "json",
    "struct",
    "threading",
    "ctypes",
    "ctypes.wintypes",
    "importlib",
    "pathlib",
    "typing",
)

_ERROR_ALREADY_EXISTS_HRESULT: Final = 0x800700B7
_HANDLE_FLAG_INHERIT: Final = 0x1
_EXTENDED_STARTUPINFO_PRESENT: Final = 0x00080000
_CREATE_SUSPENDED: Final = 0x00000004
_CREATE_UNICODE_ENVIRONMENT: Final = 0x00000400
# No console at all (a console host cannot start inside the AppContainer).
_DETACHED_PROCESS: Final = 0x00000008
_STARTF_USESTDHANDLES: Final = 0x00000100
_ATTRIBUTE_HANDLE_LIST: Final = 0x00020002
_ATTRIBUTE_SECURITY_CAPABILITIES: Final = 0x00020009
_ATTRIBUTE_CHILD_PROCESS_POLICY: Final = 0x0002000E
_CHILD_PROCESS_RESTRICTED: Final = 0x01
_JOB_LIMIT_ACTIVE_PROCESS: Final = 0x00000008
_JOB_LIMIT_PRIORITY_CLASS: Final = 0x00000020
_JOB_LIMIT_PROCESS_MEMORY: Final = 0x00000100
_JOB_LIMIT_DIE_ON_UNHANDLED_EXCEPTION: Final = 0x00000400
_JOB_LIMIT_KILL_ON_JOB_CLOSE: Final = 0x00002000
_BELOW_NORMAL_PRIORITY_CLASS: Final = 0x00004000
_JOB_EXTENDED_LIMITS: Final = 9
_JOB_UI_RESTRICTIONS: Final = 4
_JOB_CPU_RATE: Final = 15
_CPU_RATE_ENABLE_HARD_CAP: Final = 0x1 | 0x4
_UI_RESTRICT_ALL: Final = 0xFF
_WAIT_OBJECT_0: Final = 0
_SE_FILE_OBJECT: Final = 1
_DACL_SECURITY_INFORMATION: Final = 0x4
_GRANT_ACCESS: Final = 1
_SUB_CONTAINERS_AND_OBJECTS_INHERIT: Final = 0x3
_TRUSTEE_IS_SID: Final = 0
_TRUSTEE_IS_WELL_KNOWN_GROUP: Final = 5
_FILE_READ_AND_EXECUTE: Final = 0x001200A9
# Any of these in an entry for an AppContainer SID would let a plugin change the runtime folder:
# write data, append, write extended attributes, delete a child, write attributes, delete,
# change the ACL or the owner, generic write or all.
_CHANGE_RIGHTS: Final = (
    0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000
)
_ACCESS_ALLOWED_ACE_TYPE: Final = 0
# Every AppContainer and capability SID starts with this.
_APP_PACKAGE_AUTHORITY: Final = "S-1-15-"
_PEAK_MARGIN: Final = 16 * 1024 * 1024


class WindowsSandboxError(OSError):
    """A Windows call the layer needs failed."""


# -- structures -------------------------------------------------------------------------------


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _SecurityCapabilities(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.c_void_p),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    ]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _CpuRate(ctypes.Structure):
    _fields_ = [("ControlFlags", wintypes.DWORD), ("CpuRate", wintypes.DWORD)]


class _UiRestrictions(ctypes.Structure):
    _fields_ = [("UIRestrictionsClass", wintypes.DWORD)]


class _Trustee(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", ctypes.c_void_p),
        ("MultipleTrusteeOperation", ctypes.c_int),
        ("TrusteeForm", ctypes.c_int),
        ("TrusteeType", ctypes.c_int),
        ("ptstrName", ctypes.c_void_p),
    ]


class _ExplicitAccess(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", wintypes.DWORD),
        ("grfAccessMode", ctypes.c_int),
        ("grfInheritance", wintypes.DWORD),
        ("Trustee", _Trustee),
    ]


class _Acl(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", wintypes.WORD),
        ("AceCount", wintypes.WORD),
        ("Sbz2", wintypes.WORD),
    ]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", wintypes.WORD),
    ]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [("Header", _AceHeader), ("Mask", wintypes.DWORD), ("SidStart", wintypes.DWORD)]


# -- the Windows calls ------------------------------------------------------------------------


class _Api:
    """kernel32, userenv and advapi32 with their prototypes."""

    def __init__(self) -> None:
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self.userenv = ctypes.WinDLL("userenv", use_last_error=True)
        k, a, u = self.kernel32, self.advapi32, self.userenv
        handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        pointer = ctypes.c_void_p
        self._prototype(
            k.CreatePipe,
            boolean,
            ctypes.POINTER(handle),
            ctypes.POINTER(handle),
            ctypes.POINTER(_SecurityAttributes),
            dword,
        )
        self._prototype(k.SetHandleInformation, boolean, handle, dword, dword)
        self._prototype(
            k.InitializeProcThreadAttributeList,
            boolean,
            pointer,
            dword,
            dword,
            ctypes.POINTER(ctypes.c_size_t),
        )
        self._prototype(
            k.UpdateProcThreadAttribute,
            boolean,
            pointer,
            dword,
            ctypes.c_size_t,
            pointer,
            ctypes.c_size_t,
            pointer,
            pointer,
        )
        self._prototype(k.DeleteProcThreadAttributeList, None, pointer)
        self._prototype(
            k.CreateProcessW,
            boolean,
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            pointer,
            pointer,
            boolean,
            dword,
            pointer,
            wintypes.LPCWSTR,
            ctypes.POINTER(_StartupInfoEx),
            ctypes.POINTER(_ProcessInformation),
        )
        self._prototype(k.CreateJobObjectW, handle, pointer, wintypes.LPCWSTR)
        self._prototype(k.SetInformationJobObject, boolean, handle, ctypes.c_int, pointer, dword)
        self._prototype(
            k.QueryInformationJobObject,
            boolean,
            handle,
            ctypes.c_int,
            pointer,
            dword,
            ctypes.POINTER(dword),
        )
        self._prototype(k.AssignProcessToJobObject, boolean, handle, handle)
        self._prototype(k.ResumeThread, dword, handle)
        self._prototype(k.TerminateJobObject, boolean, handle, wintypes.UINT)
        self._prototype(k.TerminateProcess, boolean, handle, wintypes.UINT)
        self._prototype(k.WaitForSingleObject, dword, handle, dword)
        self._prototype(k.GetExitCodeProcess, boolean, handle, ctypes.POINTER(dword))
        self._prototype(k.CloseHandle, boolean, handle)
        self._prototype(k.LocalFree, pointer, pointer)
        self._prototype(
            u.CreateAppContainerProfile,
            ctypes.c_long,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            pointer,
            dword,
            ctypes.POINTER(pointer),
        )
        self._prototype(
            u.DeriveAppContainerSidFromAppContainerName,
            ctypes.c_long,
            wintypes.LPCWSTR,
            ctypes.POINTER(pointer),
        )
        self._prototype(u.DeleteAppContainerProfile, ctypes.c_long, wintypes.LPCWSTR)
        self._prototype(a.FreeSid, pointer, pointer)
        self._prototype(a.ConvertSidToStringSidW, boolean, pointer, ctypes.POINTER(pointer))
        self._prototype(a.GetAce, boolean, pointer, dword, ctypes.POINTER(pointer))
        self._prototype(a.EqualSid, boolean, pointer, pointer)
        self._prototype(a.IsValidSid, boolean, pointer)
        self._prototype(
            a.SetEntriesInAclW,
            dword,
            wintypes.ULONG,
            ctypes.POINTER(_ExplicitAccess),
            pointer,
            ctypes.POINTER(pointer),
        )
        self._prototype(
            a.GetNamedSecurityInfoW,
            dword,
            wintypes.LPCWSTR,
            ctypes.c_int,
            dword,
            pointer,
            pointer,
            ctypes.POINTER(pointer),
            pointer,
            ctypes.POINTER(pointer),
        )
        self._prototype(
            a.SetNamedSecurityInfoW,
            dword,
            wintypes.LPWSTR,
            ctypes.c_int,
            dword,
            pointer,
            pointer,
            pointer,
            pointer,
        )

    @staticmethod
    def _prototype(function: Any, restype: Any, *argtypes: Any) -> None:
        function.restype = restype
        function.argtypes = list(argtypes)

    def check(self, ok: object, what: str) -> None:
        if not ok:
            raise WindowsSandboxError(ctypes.get_last_error(), f"{what} failed.")


_API: _Api | None = None


def api() -> _Api:
    global _API
    if _API is None:
        _API = _Api()
    return _API


def available() -> bool:
    """Whether this Windows has AppContainers (8 and later) and these calls."""

    if sys.platform != "win32":
        return False
    try:
        api()
    except (OSError, AttributeError):
        return False
    return True


# -- the AppContainer profile -----------------------------------------------------------------


class AppContainerSid:
    """An AppContainer's SID (freed with :meth:`free`) and its string form."""

    def __init__(self, pointer: ctypes.c_void_p, name: str) -> None:
        self.pointer = pointer
        self.name = name
        text = ctypes.c_void_p()
        api().check(
            api().advapi32.ConvertSidToStringSidW(pointer, ctypes.byref(text)),
            "ConvertSidToStringSid",
        )
        try:
            self.text = ctypes.wstring_at(text.value or 0)
        finally:
            api().kernel32.LocalFree(text)

    def free(self) -> None:
        if self.pointer:
            api().advapi32.FreeSid(self.pointer)
            self.pointer = ctypes.c_void_p()


def plugin_profile(prefix: str, plugin_id: str | None) -> str:
    """The profile name of ``plugin_id`` under ``prefix`` (the prefix itself without an id)."""

    if not plugin_id:
        return prefix
    return f"{prefix}.{hashlib.sha256(plugin_id.encode('utf-8')).hexdigest()[:16]}"


def ensure_profile(name: str = PROFILE_NAME, display: str = PROFILE_DISPLAY) -> AppContainerSid:
    """The profile ``name`` (created when missing; no capabilities) and its SID."""

    sid = ctypes.c_void_p()
    result = api().userenv.CreateAppContainerProfile(
        name, display, PROFILE_DESCRIPTION, None, 0, ctypes.byref(sid)
    )
    if result & 0xFFFFFFFF == _ERROR_ALREADY_EXISTS_HRESULT:
        result = api().userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
    if result != 0 or not sid.value:
        raise WindowsSandboxError(result & 0xFFFFFFFF, "The AppContainer profile is not available.")
    return AppContainerSid(sid, name)


def delete_profile(name: str) -> bool:
    """Delete the profile ``name`` (its folder and registry entries); whether it existed."""

    result = int(api().userenv.DeleteAppContainerProfile(name))
    return result == 0


def registered_profiles() -> list[str]:
    """Every AppContainer profile registered for this user, by name (read-only)."""

    import winreg

    key = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
        r"\AppContainer\Mappings"
    )
    names: list[str] = []
    try:
        mappings = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
    except OSError:
        return names
    with mappings:
        index = 0
        while True:
            try:
                sid_text = winreg.EnumKey(mappings, index)
            except OSError:
                return names
            index += 1
            try:
                with winreg.OpenKey(mappings, sid_text) as entry:
                    moniker, _kind = winreg.QueryValueEx(entry, "Moniker")
            except OSError:
                continue
            if isinstance(moniker, str):
                names.append(moniker)


def profile_exists(name: str) -> bool:
    """Whether the profile ``name`` is registered for this user (read-only)."""

    import winreg

    key = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
        r"\AppContainer\Mappings"
    )
    try:
        mappings = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key)
    except OSError:
        return False
    with mappings:
        index = 0
        while True:
            try:
                sid_text = winreg.EnumKey(mappings, index)
            except OSError:
                return False
            index += 1
            try:
                with winreg.OpenKey(mappings, sid_text) as entry:
                    moniker, _kind = winreg.QueryValueEx(entry, "Moniker")
            except OSError:
                continue
            if str(moniker).casefold() == name.casefold():
                return True


# -- the runtime folder -----------------------------------------------------------------------


def grant_read_execute(path: Path, sid: AppContainerSid) -> None:
    """Add an inheritable read-and-execute entry for ``sid`` to ``path``'s ACL."""

    calls = api()
    old_dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    result = calls.advapi32.GetNamedSecurityInfoW(
        str(path),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(old_dacl),
        None,
        ctypes.byref(descriptor),
    )
    if result != 0:
        raise WindowsSandboxError(result, "Reading the runtime folder's ACL failed.")
    new_dacl = ctypes.c_void_p()
    try:
        entry = _ExplicitAccess()
        entry.grfAccessPermissions = _FILE_READ_AND_EXECUTE
        entry.grfAccessMode = _GRANT_ACCESS
        entry.grfInheritance = _SUB_CONTAINERS_AND_OBJECTS_INHERIT
        entry.Trustee.TrusteeForm = _TRUSTEE_IS_SID
        entry.Trustee.TrusteeType = _TRUSTEE_IS_WELL_KNOWN_GROUP
        entry.Trustee.ptstrName = sid.pointer
        result = calls.advapi32.SetEntriesInAclW(
            1, ctypes.byref(entry), old_dacl, ctypes.byref(new_dacl)
        )
        if result != 0:
            raise WindowsSandboxError(result, "Building the runtime folder's ACL failed.")
        result = calls.advapi32.SetNamedSecurityInfoW(
            str(path), _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None, new_dacl, None
        )
        if result != 0:
            raise WindowsSandboxError(result, "Setting the runtime folder's ACL failed.")
    finally:
        if new_dacl.value:
            calls.kernel32.LocalFree(new_dacl)
        if descriptor.value:
            calls.kernel32.LocalFree(descriptor)


def _base_python() -> Path:
    executable = getattr(sys, "_base_executable", None) or sys.executable
    return Path(executable).resolve()


_DISCOVERY: Final = """
import json, sys
host, extra_dirs, modules = sys.argv[1], json.loads(sys.argv[2]), json.loads(sys.argv[3])
sys.path[:0] = [host, *extra_dirs]
import child
import engine
engine.load_wasmtime()
import wasmtime.component
for name in modules:
    __import__(name)
files = sorted({getattr(m, "__file__", None) or "" for m in list(sys.modules.values())})
print(json.dumps([f for f in files if f]))
"""


def _discover(base: Path, extra_dirs: Sequence[str], modules: Sequence[str]) -> list[Path]:
    from beatneat.application.plugin_process import PLUGIN_HOST_DIR, wasmtime_paths

    completed = subprocess.run(  # nosec B603 # our own Python, fixed arguments, no shell
        [
            str(base),
            "-I",
            "-S",
            "-B",
            "-c",
            _DISCOVERY,
            str(PLUGIN_HOST_DIR),
            json.dumps([*wasmtime_paths(), *extra_dirs]),
            json.dumps(list(modules)),
        ],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if completed.returncode != 0:
        raise WindowsSandboxError(0, "The plugin host's modules could not be listed.")
    return [Path(item) for item in json.loads(completed.stdout.decode("utf-8"))]


def _copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def runtime_key(files: Sequence[Path], modules: Sequence[str]) -> str:
    """What the runtime folder is built from; another key means another folder."""

    from beatneat.application.plugin_process import wasmtime_version

    document = {
        "python": sys.version,
        "base": str(_base_python()),
        "wasmtime": wasmtime_version(),
        "files": [
            [path.name, hashlib.sha256(path.read_bytes()).hexdigest()]
            for path in sorted(files, key=lambda item: item.name)
        ],
        "modules": sorted(modules),
    }
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _contents(folder: Path) -> dict[str, list[Any]]:
    """Every regular file under ``folder`` but ``ready.json``: its size and SHA-256, by path.
    A link or a reparse point refuses the folder."""

    found: dict[str, list[Any]] = {}
    pending = [folder]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            children = list(entries)
        for entry in children:
            status = entry.stat(follow_symlinks=False)
            if entry.is_symlink() or getattr(status, "st_file_attributes", 0) & 0x400:
                raise WindowsSandboxError(0, "The runtime folder holds a link.")
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))
                continue
            relative = Path(entry.path).relative_to(folder).as_posix()
            if relative == READY_NAME:
                continue
            digest = hashlib.sha256()
            with open(entry.path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            found[relative] = [status.st_size, digest.hexdigest()]
    return found


def _ready_document(folder: Path) -> dict[str, Any] | None:
    try:
        with (folder / READY_NAME).open("rb") as handle:
            data = handle.read(16 * 1024 * 1024 + 1)
        document = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(document, dict) or not isinstance(document.get("files"), dict):
        return None
    return document


def verify_runtime(folder: Path, key: str | None = None) -> bool:
    """Whether ``folder`` is still exactly the runtime folder it was built as: ``ready.json``
    lists every file with its size and SHA-256 (and the key it was built for), and the folder
    holds those files and nothing more. ``ready.json`` alone never counts."""

    document = _ready_document(folder)
    if document is None or (key is not None and document.get("key") != key):
        return False
    try:
        return bool(_contents(folder) == document["files"])
    except (OSError, WindowsSandboxError):
        return False


def _sid_text(pointer: int) -> str:
    calls = api()
    text = ctypes.c_void_p()
    if not calls.advapi32.ConvertSidToStringSidW(ctypes.c_void_p(pointer), ctypes.byref(text)):
        return ""
    try:
        return ctypes.wstring_at(text.value or 0)
    finally:
        calls.kernel32.LocalFree(text)


def runtime_acl(path: Path, sid: AppContainerSid | None = None) -> tuple[bool, bool]:
    """``path``'s ACL: (whether it is safe, whether ``sid`` may read and execute). Safe means no
    entry gives an AppContainer or capability SID a right to change anything."""

    calls = api()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    result = calls.advapi32.GetNamedSecurityInfoW(
        str(path),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if result != 0:
        raise WindowsSandboxError(result, "Reading the runtime folder's ACL failed.")
    safe, readable = True, False
    try:
        if not dacl.value:
            return False, False  # no DACL: everyone may do anything
        acl = _Acl.from_address(dacl.value)
        for index in range(acl.AceCount):
            ace = ctypes.c_void_p()
            if not calls.advapi32.GetAce(dacl, index, ctypes.byref(ace)) or not ace.value:
                return False, False
            header = _AceHeader.from_address(ace.value)
            if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                continue
            allowed = _AccessAllowedAce.from_address(ace.value)
            sid_address = ace.value + _AccessAllowedAce.SidStart.offset
            text = _sid_text(sid_address)
            if text.startswith(_APP_PACKAGE_AUTHORITY) and allowed.Mask & _CHANGE_RIGHTS:
                safe = False
            if sid is not None and calls.advapi32.EqualSid(
                ctypes.c_void_p(sid_address), sid.pointer
            ):
                readable = readable or (
                    allowed.Mask & _FILE_READ_AND_EXECUTE == _FILE_READ_AND_EXECUTE
                )
    finally:
        if descriptor.value:
            calls.kernel32.LocalFree(descriptor)
    return safe, readable


def grant_runtime(folder: Path, sid: AppContainerSid) -> None:
    """``sid`` may read and execute in ``folder`` (its entry added once), and nothing in the
    folder's ACL lets an AppContainer change it."""

    safe, readable = runtime_acl(folder, sid)
    if not safe:
        raise WindowsSandboxError(0, "The runtime folder's ACL lets a plugin change it.")
    if not readable:
        grant_read_execute(folder, sid)
        safe, readable = runtime_acl(folder, sid)
        if not safe or not readable:
            raise WindowsSandboxError(0, "The runtime folder's ACL could not be set.")


def _set_aside(folder: Path) -> None:
    """A runtime folder that failed its check is renamed, never deleted, and never used."""

    with contextlib.suppress(OSError):
        os.replace(folder, folder.with_name(f"{folder.name}.set-aside-{secrets.token_hex(4)}"))


def build_runtime(
    host_dir: Path,
    *,
    extra_files: Sequence[Path] = (),
    extra_modules: Sequence[str] = (),
) -> Path:
    """The runtime folder (built once; used again only while :func:`verify_runtime` and its ACL
    check hold; otherwise set aside and built again)."""

    from beatneat.application.plugin_process import PLUGIN_HOST_DIR, wasmtime_paths

    files = [PLUGIN_HOST_DIR / name for name in HOST_FILES] + [Path(path) for path in extra_files]
    modules = [*HOST_MODULES, *extra_modules]
    key = runtime_key(files, modules)
    final = host_dir / f"runtime-{key}"
    if final.exists():
        if verify_runtime(final, key) and runtime_acl(final)[0]:
            return final
        _set_aside(final)
    host_dir.mkdir(parents=True, exist_ok=True)
    staging = host_dir / f"staging-{key}-{secrets.token_hex(4)}"
    staging.mkdir()
    try:
        base = _base_python().parent
        for name in (
            "python.exe",
            "python3.dll",
            f"python3{sys.version_info.minor}.dll",
            "vcruntime140.dll",
            "vcruntime140_1.dll",
        ):
            if (base / name).is_file():
                _copy(base / name, staging / name)
        libraries, extensions = base / "Lib", base / "DLLs"
        extra_dirs = sorted({str(Path(path).resolve().parent) for path in extra_files})
        for path in _discover(base / "python.exe", extra_dirs, modules):
            resolved = path.resolve()
            for root, target in ((libraries, "Lib"), (extensions, "DLLs")):
                if resolved.is_relative_to(root) and resolved.is_file():
                    _copy(resolved, staging / target / resolved.relative_to(root))
        shutil.copytree(
            libraries / "encodings",
            staging / "Lib" / "encodings",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for library in extensions.glob("libffi*.dll"):
            _copy(library, staging / "DLLs" / library.name)
        for site in wasmtime_paths():
            shutil.copytree(
                Path(site) / "wasmtime",
                staging / "site" / "wasmtime",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        for path in files:
            _copy(path, staging / path.name)
        (staging / f"python3{sys.version_info.minor}._pth").write_text(
            "Lib\nDLLs\nsite\n.\n", encoding="ascii"
        )
        subprocess.run(  # nosec B603 # our own Python, fixed arguments, no shell
            [str(base / "python.exe"), "-I", "-S", "-m", "compileall", "-q", str(staging)],
            capture_output=True,
            timeout=300,
            check=False,
        )
        (staging / READY_NAME).write_text(
            json.dumps({"key": key, "files": _contents(staging)}, sort_keys=True),
            encoding="utf-8",
        )
        try:
            os.replace(staging, final)
        except OSError:
            if not verify_runtime(final, key):
                raise
            shutil.rmtree(staging, ignore_errors=True)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    for stale in host_dir.glob("runtime-*"):
        if stale != final and ".set-aside-" not in stale.name:
            shutil.rmtree(stale, ignore_errors=True)
    return final


# -- the job and the process ------------------------------------------------------------------


def create_job(memory_bytes: int, cpu_percent: int) -> int:
    """A job holding one process at most ``memory_bytes``, capped at ``cpu_percent``."""

    calls = api()
    job = calls.kernel32.CreateJobObjectW(None, None)
    if not job:
        raise WindowsSandboxError(ctypes.get_last_error(), "CreateJobObject failed.")
    try:
        limits = _ExtendedLimits()
        basic = limits.BasicLimitInformation
        basic.LimitFlags = (
            _JOB_LIMIT_ACTIVE_PROCESS
            | _JOB_LIMIT_PRIORITY_CLASS
            | _JOB_LIMIT_PROCESS_MEMORY
            | _JOB_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
            | _JOB_LIMIT_KILL_ON_JOB_CLOSE
        )
        basic.ActiveProcessLimit = 1
        basic.PriorityClass = _BELOW_NORMAL_PRIORITY_CLASS
        limits.ProcessMemoryLimit = memory_bytes
        calls.check(
            calls.kernel32.SetInformationJobObject(
                job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ),
            "Setting the job's limits",
        )
        rate = _CpuRate(_CPU_RATE_ENABLE_HARD_CAP, max(1, min(100, cpu_percent)) * 100)
        calls.check(
            calls.kernel32.SetInformationJobObject(
                job, _JOB_CPU_RATE, ctypes.byref(rate), ctypes.sizeof(rate)
            ),
            "Setting the job's CPU rate",
        )
        ui = _UiRestrictions(_UI_RESTRICT_ALL)
        calls.check(
            calls.kernel32.SetInformationJobObject(
                job, _JOB_UI_RESTRICTIONS, ctypes.byref(ui), ctypes.sizeof(ui)
            ),
            "Setting the job's desktop limits",
        )
    except BaseException:
        calls.kernel32.CloseHandle(job)
        raise
    return int(job)


def environment_block(names: Iterable[str], fixed: Mapping[str, str] | None = None) -> str:
    """A Unicode environment block holding only ``names`` and the ``fixed`` values (its final
    NUL comes with the buffer)."""

    entries = [f"{name}={os.environ[name]}" for name in names if os.environ.get(name)]
    entries += [f"{name}={value}" for name, value in (fixed or {}).items()]
    return "".join(f"{entry}\0" for entry in sorted(entries, key=str.casefold)) or "\0"


def _pipe() -> tuple[int, int]:
    attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, True)
    read, write = wintypes.HANDLE(), wintypes.HANDLE()
    api().check(
        api().kernel32.CreatePipe(
            ctypes.byref(read), ctypes.byref(write), ctypes.byref(attributes), 0
        ),
        "CreatePipe",
    )
    return int(read.value or 0), int(write.value or 0)


class WindowsChild:
    """A plugin-host child in its AppContainer and job (a ``ChildProcess``)."""

    def __init__(self, process: int, job: int, pid: int, reader: IO[bytes], writer: IO[bytes]):
        self._process = process
        self._job = job
        self.pid = pid
        self.reader = reader
        self.writer = writer
        self._released = False

    def kill(self) -> None:
        if not self._released:
            api().kernel32.TerminateJobObject(self._job, 1)

    def wait(self, timeout: float) -> int | None:
        if self._released:
            return 0
        if api().kernel32.WaitForSingleObject(self._process, int(max(0.0, timeout) * 1000)) != (
            _WAIT_OBJECT_0
        ):
            return None
        code = wintypes.DWORD()
        api().kernel32.GetExitCodeProcess(self._process, ctypes.byref(code))
        return int(code.value)

    def memory_exhausted(self) -> bool:
        if self._released:
            return False
        limits = _ExtendedLimits()
        if not api().kernel32.QueryInformationJobObject(
            self._job, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits), None
        ):
            return False
        return bool(limits.PeakProcessMemoryUsed + _PEAK_MARGIN >= limits.ProcessMemoryLimit)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        for stream in (self.reader, self.writer):
            with contextlib.suppress(OSError):
                stream.close()
        api().kernel32.TerminateJobObject(self._job, 1)
        api().kernel32.CloseHandle(self._process)
        api().kernel32.CloseHandle(self._job)


def launch(
    runtime: Path,
    sid: AppContainerSid,
    script: str,
    *,
    memory_bytes: int,
    cpu_percent: int,
) -> WindowsChild:
    """Start ``runtime``'s Python on ``script`` in the AppContainer ``sid`` inside a new job."""

    from beatneat.application.plugin_process import CHILD_FIXED_ENVIRONMENT

    calls = api()
    k = calls.kernel32
    child_in, parent_out = _pipe()
    parent_in, child_out = _pipe()
    job = 0
    attributes = None
    try:
        for handle in (parent_out, parent_in):
            calls.check(
                k.SetHandleInformation(handle, _HANDLE_FLAG_INHERIT, 0), "SetHandleInformation"
            )
        job = create_job(memory_bytes, cpu_percent)
        size = ctypes.c_size_t()
        k.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        calls.check(
            k.InitializeProcThreadAttributeList(attributes, 3, 0, ctypes.byref(size)),
            "InitializeProcThreadAttributeList",
        )
        capabilities = _SecurityCapabilities(sid.pointer, None, 0, 0)
        handles = (wintypes.HANDLE * 2)(child_in, child_out)
        policy = wintypes.DWORD(_CHILD_PROCESS_RESTRICTED)
        for attribute, value, length in (
            (
                _ATTRIBUTE_SECURITY_CAPABILITIES,
                ctypes.byref(capabilities),
                ctypes.sizeof(capabilities),
            ),
            (_ATTRIBUTE_HANDLE_LIST, ctypes.byref(handles), ctypes.sizeof(handles)),
            (_ATTRIBUTE_CHILD_PROCESS_POLICY, ctypes.byref(policy), ctypes.sizeof(policy)),
        ):
            calls.check(
                k.UpdateProcThreadAttribute(
                    attributes,
                    0,
                    attribute,
                    ctypes.cast(value, ctypes.c_void_p),
                    length,
                    None,
                    None,
                ),
                "UpdateProcThreadAttribute",
            )
        startup = _StartupInfoEx()
        startup.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        startup.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput = child_in
        startup.StartupInfo.hStdOutput = child_out
        startup.StartupInfo.hStdError = None
        startup.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
        python = runtime / "python.exe"
        command = ctypes.create_unicode_buffer(
            subprocess.list2cmdline([str(python), "-I", "-S", "-B", str(runtime / script)])
        )
        environment = ctypes.create_unicode_buffer(
            environment_block(CHILD_ENVIRONMENT, CHILD_FIXED_ENVIRONMENT)
        )
        information = _ProcessInformation()
        calls.check(
            k.CreateProcessW(
                str(python),
                command,
                None,
                None,
                True,
                _EXTENDED_STARTUPINFO_PRESENT
                | _CREATE_SUSPENDED
                | _CREATE_UNICODE_ENVIRONMENT
                | _DETACHED_PROCESS,
                ctypes.cast(environment, ctypes.c_void_p),
                str(runtime),
                ctypes.byref(startup),
                ctypes.byref(information),
            ),
            "CreateProcess in the AppContainer",
        )
        try:
            calls.check(
                k.AssignProcessToJobObject(job, information.hProcess), "AssignProcessToJobObject"
            )
            k.ResumeThread(information.hThread)
        except BaseException:
            k.TerminateProcess(information.hProcess, 1)
            k.CloseHandle(information.hProcess)
            raise
        finally:
            k.CloseHandle(information.hThread)
    except BaseException:
        for handle in (parent_out, parent_in):
            k.CloseHandle(handle)
        if job:
            k.CloseHandle(job)
        raise
    finally:
        if attributes is not None:
            k.DeleteProcThreadAttributeList(attributes)
        for handle in (child_in, child_out):
            k.CloseHandle(handle)
    import msvcrt  # Windows only; this module is imported on every system for its checks

    reader = os.fdopen(msvcrt.open_osfhandle(parent_in, os.O_RDONLY), "rb", buffering=0)
    writer = os.fdopen(msvcrt.open_osfhandle(parent_out, os.O_WRONLY), "wb", buffering=0)
    return WindowsChild(
        int(information.hProcess), job, int(information.dwProcessId), reader, writer
    )


# -- the launcher -----------------------------------------------------------------------------


class WindowsLauncher:
    """Plugin-host children in each plugin's own AppContainer and a job (a ``Launcher``).

    ``profile`` is the prefix of the profiles' names; a child started without a plugin id (the
    host's own checks) runs in the profile of that name."""

    def __init__(
        self,
        host_dir: Path | None = None,
        *,
        profile: str = PROFILE_NAME,
        extra_files: Iterable[Path] = (),
        extra_modules: Iterable[str] = (),
    ) -> None:
        self._host_dir = host_dir
        self.profile = profile
        self._extra_files = tuple(Path(path) for path in extra_files)
        self._extra_modules = tuple(extra_modules)
        self._sids: dict[str, AppContainerSid] = {}
        # Every profile this launcher created or opened (its owner deletes only these).
        self.profiles: set[str] = set()
        self.runtime: Path | None = None

    @property
    def host_dir(self) -> Path:
        """Where the runtime folder is kept (the app's data folder unless one was given)."""

        if self._host_dir is None:
            from beatneat.application.plugin_process import default_host_dir

            self._host_dir = default_host_dir()
        return self._host_dir

    def os_layer(self) -> OsLayer:
        from beatneat.application.plugin_process import OsLayer

        if not available():
            return OsLayer(None, "", reason="This Windows gives no AppContainer.")
        return OsLayer(
            "appcontainer+job",
            "a Windows AppContainer of its own and a job",
            {"profile": self.profile, "per_plugin": True},
        )

    def prepare(self, plugin_id: str | None = None) -> Path:
        """``plugin_id``'s profile and the runtime folder (each created once, checked before it
        is used again), with read and execute for that profile's SID."""

        name = plugin_profile(self.profile, plugin_id)
        sid = self._sids.get(name)
        if sid is None:
            sid = ensure_profile(name)
            self._sids[name] = sid
            self.profiles.add(name)
        if self.runtime is None or not self.runtime.is_dir():
            self.runtime = build_runtime(
                self.host_dir, extra_files=self._extra_files, extra_modules=self._extra_modules
            )
        grant_runtime(self.runtime, sid)
        return self.runtime

    def launch(
        self, limits: RuntimeLimits, script: Path, *, plugin_id: str | None = None
    ) -> tuple[WindowsChild, dict[str, Any]]:
        """Start the child in ``plugin_id``'s prepared AppContainer. Preparation (the profile,
        the runtime folder's build and check, the grant) is :meth:`prepare`'s alone, before a
        batch's clock starts; a launch never repeats it, so it stays inside the deadline."""

        from beatneat.application.plugin_process import CHILD_NICE, HOST_OVERHEAD_MB

        runtime = self.runtime
        sid = self._sids.get(plugin_profile(self.profile, plugin_id))
        if runtime is None or sid is None or not runtime.is_dir():
            raise WindowsSandboxError(0, "The plugin's sandbox was not prepared.")
        if not (runtime / script.name).is_file():
            raise WindowsSandboxError(0, "The plugin host's script is not in the runtime folder.")
        child = launch(
            runtime,
            sid,
            script.name,
            memory_bytes=(limits.memory_mb + HOST_OVERHEAD_MB) * 1024 * 1024,
            cpu_percent=limits.cpu_percent,
        )
        return child, {"platform": "win32", "nice": CHILD_NICE}

    def forget(self, plugin_id: str) -> bool:
        """Delete ``plugin_id``'s own AppContainer profile (its folder and registry entries),
        once the plugin is removed; whether one was deleted. The runtime folder's entry for its
        SID stays harmless: the SID belongs to no profile any more."""

        if not available():
            return False
        name = plugin_profile(self.profile, plugin_id)
        sid = self._sids.pop(name, None)
        if sid is not None:
            sid.free()
        if not profile_exists(name):
            return False
        removed = delete_profile(name)
        self.profiles.discard(name)
        return removed

    def verify(self, layers: Mapping[str, Any]) -> bool:
        return (
            layers.get("platform") == "win32"
            and layers.get("appcontainer") is True
            and layers.get("job") is True
        )

    def before_call(self, child: Any, seconds: float) -> None:
        return None

    def forget_all(self) -> None:
        """The sandbox was removed (``plugin_sandbox_cleanup``): every profile and the runtime
        folder are made afresh at the next start."""

        self.close()
        self.profiles.clear()
        self.runtime = None

    def close(self) -> None:
        for sid in self._sids.values():
            sid.free()
        self._sids.clear()


__all__ = [
    "HOST_FILES",
    "PROFILE_NAME",
    "AppContainerSid",
    "WindowsChild",
    "WindowsLauncher",
    "WindowsSandboxError",
    "available",
    "build_runtime",
    "create_job",
    "delete_profile",
    "ensure_profile",
    "grant_read_execute",
    "grant_runtime",
    "launch",
    "plugin_profile",
    "profile_exists",
    "registered_profiles",
    "runtime_acl",
    "verify_runtime",
]
