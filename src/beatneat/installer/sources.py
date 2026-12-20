"""Where a version comes from: a local folder, an archive, a git ref or a GitHub release.

Every source is prepared into a staging folder holding one source tree (``pyproject.toml``,
``uv.lock``, ``src/beatneat``), which :func:`copy_source_tree` copies into its version folder.

**GitHub releases are verified as ``beatneat update-check`` verifies them**
(``application/update_check.py``): only an immutable, final (not draft, not pre-release) release
whose page is the project's own, with the exact asset (here the source archive
``beatneat-X.Y.Z.tar.gz`` CI builds and attests), GitHub's SHA-256 digest of it, and a build
attestation of that digest by the project's repository. The download is then checked against the
digest before it is opened. A sandbox may point the source at a local fake of the GitHub API.

Archives are opened safely: no absolute path, no ``..``, no link, no device (tar's ``data``
filter), and a size bound.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tarfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path, PurePosixPath
from typing import Final
from urllib.parse import urlsplit

from beatneat.github_release import (
    DOWNLOAD_PREFIX,
    RELEASE_ASSET_HOST,
    RELEASE_PAGE_PREFIX,
    REPOSITORY,
    REPOSITORY_ID,
    has_repository_attestation,
    matches_release_url,
)
from beatneat.installation_stamp import STAMP_NAME
from beatneat.installer.environment import InstallerEnvironment
from beatneat.installer.layout import read_source_version
from beatneat.providers.http import (
    MAXIMUM_PROVIDER_URL_LENGTH,
    HttpRequest,
    ProviderHttpError,
    ProviderResponseError,
    RedirectPolicy,
    RedirectRule,
    UrllibTransport,
)

GITHUB_API: Final = "https://api.github.com"
_SHA256: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
_GIT_COMMIT: Final = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_VERSION: Final = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
MAX_ARCHIVE_BYTES: Final = 200 * 1024 * 1024
MAX_JSON_BYTES: Final = 1_500_000
INCLUDE_FILES: Final = (
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "README.md",
    "LICENSE.md",
    "THIRD_PARTY_NOTICES.md",
    "CHANGELOG.md",
    "install.ps1",
    "install.sh",
    "install.cmd",
)
INCLUDE_DIRS: Final = ("src",)
_SKIP_NAMES: Final = frozenset(
    {"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", STAMP_NAME}
)
_SKIP_SUFFIXES: Final = (".pyc", ".pyo")


class SourceError(RuntimeError):
    """A source that cannot be used; the message says why."""


@dataclass(frozen=True, slots=True)
class PreparedSource:
    folder: Path
    version: str
    description: dict[str, str]


def copy_source_tree(
    source: Path, target: Path, *, progress: Callable[[int], None] | None = None
) -> int:
    """Copy the curated parts of a source tree (no tests, no caches, no ``.env``, no links)."""

    copied = 0
    target.mkdir(parents=True, exist_ok=False)
    for name in INCLUDE_FILES:
        path = source / name
        if path.is_file() and not path.is_symlink():
            shutil.copy2(path, target / name)
            copied += 1
    for name in INCLUDE_DIRS:
        root = source / name
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(source)
            if any(part in _SKIP_NAMES for part in relative.parts):
                continue
            if (
                path.is_symlink()
                or path.suffix in _SKIP_SUFFIXES
                or path.name.startswith(".installation-stamp-")
            ):
                continue
            destination = target / relative
            if path.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
                copied += 1
                if progress is not None and copied % 200 == 0:
                    progress(copied)
    return copied


def find_source_root(folder: Path) -> Path:
    """The folder (``folder`` or one level below, as in an sdist) holding the source tree."""

    candidates = (
        [folder, *sorted(p for p in folder.iterdir() if p.is_dir())] if folder.is_dir() else []
    )
    for candidate in candidates:
        if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "beatneat").is_dir():
            return candidate
    raise SourceError(f"{folder} holds no BeatNeat source tree")


def _safe_member_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or (path.parts and ":" in path.parts[0]):
        raise SourceError(f"the archive holds an unsafe path: {name}")
    return path


def extract_archive(archive: Path, destination: Path) -> Path:
    """Extract a ``.zip`` or ``.tar.gz`` safely into ``destination``; its source root."""

    if archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise SourceError(f"{archive.name} is larger than a BeatNeat source archive can be")
    destination.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as bundle:
            total = 0
            for info in bundle.infolist():
                _safe_member_path(info.filename)
                total += info.file_size
                if total > MAX_ARCHIVE_BYTES * 4:
                    raise SourceError("the archive expands beyond the allowed size")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise SourceError(f"the archive holds a link: {info.filename}")
            bundle.extractall(destination)  # nosec B202 # every member checked above
    elif name.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                _safe_member_path(member.name)
                if not (member.isfile() or member.isdir()):
                    raise SourceError(f"the archive holds a link or device: {member.name}")
            bundle.extractall(destination, filter="data")
    else:
        raise SourceError(f"{archive.name}: use a .zip or .tar.gz archive")
    return find_source_root(destination)


def prepare_local(location: Path, staging: Path) -> PreparedSource:
    """A source tree folder, or an archive extracted into ``staging``."""

    if location.is_dir():
        root = find_source_root(location)
        return PreparedSource(
            root, read_source_version(root), {"kind": "folder", "location": str(root)}
        )
    if location.is_file():
        root = extract_archive(location, staging / "archive")
        return PreparedSource(
            root, read_source_version(root), {"kind": "archive", "location": str(location)}
        )
    raise SourceError(f"{location} does not exist")


def prepare_git(spec: str, env: InstallerEnvironment, staging: Path) -> PreparedSource:
    """``REPOSITORY#REF``: the tree of REF from a local repository (``git archive``)."""

    repository, _, ref = spec.partition("#")
    if not repository or not ref:
        raise SourceError("a git source is git:REPOSITORY#REF (a local repository and a ref)")
    if ref.startswith("-") or any(ch.isspace() for ch in ref):
        raise SourceError(f"not a usable git ref: {ref}")
    git = shutil.which("git")
    if git is None:
        raise SourceError("git is not installed")
    staging.mkdir(parents=True, exist_ok=True)
    archive = staging / "git-source.tar"
    result = env.run(
        [git, "-C", repository, "archive", "--format=tar", f"--output={archive}", ref, "--"],
        timeout=600,
    )
    if not result.ok:
        raise SourceError(f"git could not export {ref}: {result.summary()}")
    root = extract_archive(archive, staging / "git")
    description = {"kind": "git", "location": repository, "ref": ref}
    with tarfile.open(archive, "r:") as bundle:
        commit = bundle.pax_headers.get("comment", "")
    if _GIT_COMMIT.fullmatch(commit):
        description["commit"] = commit
    return PreparedSource(root, read_source_version(root), description)


def _archive_location(location: str) -> bool:
    """Only GitHub's absolute asset origin, normal path segments and a signed query."""
    origin = f"https://{RELEASE_ASSET_HOST}/"
    if len(location) > MAXIMUM_PROVIDER_URL_LENGTH or not location.startswith(origin):
        return False
    path, marker, query = location[len(origin) :].partition("?")
    if not all(
        part not in {".", ".."} and re.fullmatch(r"[a-zA-Z0-9._~-]+", part)
        for part in path.split("/")
    ):
        return False
    return (
        not marker
        or re.fullmatch(r"(?:[a-zA-Z0-9._~!$&'()*+,;=:@/?-]|%[a-fA-F0-9]{2})+", query) is not None
    )


class JsonFetcher:
    """Bounded HTTPS GETs (a sandbox may use a loopback ``http://`` fake)."""

    def __init__(self, *, allow_loopback_http: bool, token: str | None = None) -> None:
        self.allow_loopback_http = allow_loopback_http
        self.token = token

    def _check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme == "https":
            return
        if (
            self.allow_loopback_http
            and parts.scheme == "http"
            and parts.hostname
            in {
                "127.0.0.1",
                "localhost",
            }
        ):
            return
        raise SourceError(f"refused: {url} is not an https address")

    def get(self, url: str, limit: int) -> bytes:
        self._check(url)
        headers = {"User-Agent": "BeatNeat setup", "Accept": "application/vnd.github+json"}
        if self.token and urlsplit(url).hostname == "api.github.com":
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, headers=headers)
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(request, timeout=60) as response:  # nosec B310 # scheme checked
            if response.geturl() != url:
                raise SourceError("refused: the server redirected the request")
            data: bytes = response.read(limit + 1)
        if len(data) > limit:
            raise SourceError(f"{url} answered more than {limit} bytes")
        return data

    def json(self, url: str) -> object:
        try:
            return json.loads(self.get(url, MAX_JSON_BYTES))
        except ValueError as exc:
            raise SourceError(f"{url} did not answer JSON") from exc

    def archive(self, release: VerifiedRelease) -> bytes:
        """Allow one pinned HTTPS hop for the attested archive, never for API requests."""
        url = release.asset_url
        if self.allow_loopback_http and url.startswith("http://"):
            return self.get(url, MAX_ARCHIVE_BYTES)  # direct loopback fixtures only
        expected = f"{DOWNLOAD_PREFIX}{release.tag}/beatneat-{release.version}.tar.gz"
        if not matches_release_url(url, expected):
            raise SourceError("The archive address is not the project's download.")
        policy = RedirectPolicy(
            allowed_hosts=frozenset(),
            rules=(
                RedirectRule(hosts=frozenset({"github.com"}), exact_paths=(urlsplit(url).path,)),
                RedirectRule(
                    hosts=frozenset({RELEASE_ASSET_HOST}), path_prefixes=("/",), allow_query=True
                ),
            ),
            maximum_redirects=1,
            maximum_resolved_addresses=32,
            allow_location=_archive_location,
        )
        transport = UrllibTransport(maximum_body_bytes=MAX_ARCHIVE_BYTES, redirect_policy=policy)
        request = HttpRequest(
            method="GET",
            url=url,
            headers={"Accept": "application/octet-stream", "User-Agent": "BeatNeat setup"},
            body=None,
            timeout=60,
            maximum_response_bytes=MAX_ARCHIVE_BYTES,
            deadline_seconds=900,
            unique_response_headers=frozenset({"location", "content-length"}),
        )
        try:
            response = transport.send(request)
        except (ProviderHttpError, ProviderResponseError, HTTPException, OSError, ValueError):
            # Never expose a signed Location or a remote error body through console output.
            raise SourceError("The verified GitHub archive could not be downloaded.") from None
        if response.status != 200:
            raise SourceError("GitHub did not return the complete release archive.")
        return response.body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Every redirect is refused (a token is never sent on; the answer comes from the URL)."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


@dataclass(frozen=True, slots=True)
class VerifiedRelease:
    version: str
    tag: str
    asset_url: str
    sha256: str


def verify_github_release(
    fetcher: JsonFetcher,
    *,
    api_base: str = GITHUB_API,
    download_prefix: str = DOWNLOAD_PREFIX,
    page_prefix: str = RELEASE_PAGE_PREFIX,
) -> VerifiedRelease:
    """The newest final, immutable, digest-bound, attested release (update-check's rules)."""

    listed = fetcher.json(f"{api_base}/repos/{REPOSITORY}/releases?per_page=20")
    if not isinstance(listed, list):
        raise SourceError("GitHub's release list is not a list")
    newest: tuple[tuple[int, ...], str, dict[str, object]] | None = None
    for item in listed:
        if not isinstance(item, dict) or item.get("draft") is not False:
            continue
        if item.get("prerelease") is not False:
            continue  # pre-releases are announced only, never installed
        tag = item.get("tag_name")
        if not isinstance(tag, str) or (match := _VERSION.fullmatch(tag)) is None:
            continue
        version = tuple(int(part) for part in match.groups())
        if newest is None or version > newest[0]:
            newest = (version, tag, item)
    if newest is None:
        raise SourceError(
            "GitHub has no final release to install (pre-releases are never installed)"
        )
    _, tag, release = newest
    version_text = tag.removeprefix("v")
    if release.get("immutable") is not True or not matches_release_url(
        release.get("html_url"), page_prefix + tag
    ):
        raise SourceError(f"release {tag} is not immutable, or its page is not the project's")
    asset_name = f"beatneat-{version_text}.tar.gz"
    assets = release.get("assets")
    asset = (
        next(
            (a for a in assets if isinstance(a, dict) and a.get("name") == asset_name),
            None,
        )
        if isinstance(assets, list)
        else None
    )
    if asset is None:
        raise SourceError(f"release {tag} has no source archive {asset_name}")
    digest = asset.get("digest")
    url = asset.get("browser_download_url")
    if (
        asset.get("state") != "uploaded"
        or not isinstance(digest, str)
        or _SHA256.fullmatch(digest) is None
        or not matches_release_url(url, f"{download_prefix}{tag}/{asset_name}")
    ):
        raise SourceError(f"release {tag}: the archive's integrity data is not valid")
    owner = REPOSITORY.split("/")[0]
    attestations = fetcher.json(f"{api_base}/users/{owner}/attestations/{digest}")
    items = attestations.get("attestations") if isinstance(attestations, dict) else None
    if not has_repository_attestation(items, REPOSITORY_ID):
        raise SourceError(f"release {tag}: no build attestation by the project's repository")
    return VerifiedRelease(version_text, tag, str(url), digest.removeprefix("sha256:"))


def prepare_github(
    fetcher: JsonFetcher,
    staging: Path,
    *,
    api_base: str = GITHUB_API,
    download_prefix: str = DOWNLOAD_PREFIX,
    page_prefix: str = RELEASE_PAGE_PREFIX,
) -> PreparedSource:
    release = verify_github_release(
        fetcher, api_base=api_base, download_prefix=download_prefix, page_prefix=page_prefix
    )
    data = fetcher.archive(release)
    if hashlib.sha256(data).hexdigest() != release.sha256:
        raise SourceError(f"the downloaded archive of {release.tag} does not match its digest")
    staging.mkdir(parents=True, exist_ok=True)
    archive = staging / f"beatneat-{release.version}.tar.gz"
    archive.write_bytes(data)
    root = extract_archive(archive, staging / "github")
    version = read_source_version(root)
    if version != release.version:
        raise SourceError(f"the archive of {release.tag} states version {version}")
    return PreparedSource(
        root,
        version,
        {"kind": "github", "location": release.asset_url, "sha256": release.sha256},
    )


__all__ = [
    "DOWNLOAD_PREFIX",
    "GITHUB_API",
    "INCLUDE_DIRS",
    "INCLUDE_FILES",
    "RELEASE_PAGE_PREFIX",
    "REPOSITORY",
    "REPOSITORY_ID",
    "JsonFetcher",
    "PreparedSource",
    "SourceError",
    "VerifiedRelease",
    "copy_source_tree",
    "extract_archive",
    "find_source_root",
    "prepare_git",
    "prepare_github",
    "prepare_local",
    "verify_github_release",
]
