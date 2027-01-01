"""Build and check a local BeatNeat guide from the existing Markdown, without a server."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.guide_site.catalog import PENDING, inspect_language
from scripts.guide_site.check import check_site
from scripts.guide_site.preview import localized_pages, notice
from scripts.guide_site.render import (
    ASSETS,
    ROOT,
    build_pages,
    plain,
    render,
)
from scripts.guide_site.sections import english_pages

THEME = ROOT / "scripts/guide_site/theme"
# The browser tab and the page header.
BRAND_ICONS = ("beatneat-icon-small.svg", "beatneat-icon-medium.svg")
# Drawn by scripts/build_brand_assets.py. The manifest names the pictures for a home screen.
WEB_ICONS = (
    "favicon-32.png",
    "apple-touch-icon.png",
    "icon-192.png",
    "icon-512.png",
    "icon-maskable-512.png",
    "site.webmanifest",
)
TITLE = re.compile(r'<h[1-6](?: id="[^"]*")?>(.*?)</h[1-6]>', re.S)
SECTION = re.compile(
    r'(?:<a id="([\w-]+)"></a>(?:</p>)?\s*(?:<details>\s*)?)?'
    r'<(h[1-6]|summary)(?: id="([\w-]+)")?>(.*?)</\2>',
    re.S,
)


def search_records(path: str, title: str, body: str) -> list[list[str]]:
    """One addressable entry per heading or setting, including text behind closed summaries."""
    entries: list[list[str]] = []
    sections = [match for match in SECTION.finditer(body) if match[1] or match[3]]
    for i, section in enumerate(sections):
        anchor = section[3] or section[1]
        end = sections[i + 1].start() if i + 1 < len(sections) else len(body)
        text = plain(re.sub(r"<[^>]+>", " ", body[section.end() : end]))
        entries.append([f"{path}#{anchor}", title, plain(section[4]), " ".join(text.split())])
    return entries


def prepare(workspace: Path, pages: dict[str, str], language: str | None = None) -> None:
    """Write only inside a new scratch project. The repository's Markdown remains untouched."""
    shutil.copyfile(THEME / "zensical.toml", workspace / "zensical.toml")
    templates = workspace / "theme"
    templates.mkdir()
    template = (THEME / "main.html").read_text("utf8")
    if language:
        template = template.replace(
            '<section class="welcome">', '<section class="welcome">' + notice(language)
        )
    (templates / "main.html").write_text(template, "utf8")
    (workspace / "docs").mkdir()
    (workspace / "docs/index.md").write_text("# BeatNeat Guide\n", encoding="utf8")
    for page, source in pages.items():
        path = workspace / page
        path.parent.mkdir(parents=True, exist_ok=True)
        title = plain(next(TITLE.finditer(source))[1])
        content = render(page, source, set(pages))
        path.write_text(
            f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\n---\n{content}\n",
            encoding="utf8",
        )
    (workspace / "search.js").write_text(search_script(pages), encoding="utf8")


def search_script(pages: dict[str, str]) -> str:
    records: list[list[str]] = []
    for page, source in pages.items():
        title = plain(next(TITLE.finditer(source))[1])
        output = page.removeprefix("docs/").removesuffix(".md") + ".html"
        records.extend(search_records(output, title, render(page, source, set(pages))))
    encoded = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    return f"window.guideEntries = {encoded};\n"


def verify_assets(output: Path, pages: dict[str, str]) -> None:
    """Audit both eager page loads and the files loaded on demand by search and CSS."""
    static = output / "guide"
    if (static / "search.js").read_text("utf8") != search_script(pages):
        raise ValueError("Missing or stale offline search data")
    for name in ("guide.js", "guide.css"):
        source = (THEME / name).read_text("utf8")
        if source != (static / name).read_text("utf8"):
            raise ValueError(f"Stale guide asset {name}")
        if re.search(r"https?:|@import|\b(?:fetch|XMLHttpRequest|WebSocket)\s*\(", source):
            raise ValueError(f"Unexpected network reference in {name}")
    css = (static / "guide.css").read_text("utf8")
    for font in re.findall(r"url\(([^)]+)\)", css):
        if not re.fullmatch(r"[\w-]+\.ttf", font) or not (static / font).is_file():
            raise ValueError(f"Missing local font {font}")
    for name in WEB_ICONS:
        if (THEME / name).read_bytes() != (static / name).read_bytes():
            raise ValueError(f"Stale guide icon {name}")
    for icon in json.loads((static / "site.webmanifest").read_text("utf8"))["icons"]:
        if icon["src"] not in WEB_ICONS:
            raise ValueError(f"Missing home screen icon {icon['src']}")


def generate(workspace: Path, python: Path) -> None:
    """Run the pinned tool in its isolated environment with no install or shell expansion."""
    subprocess.run(
        [str(python), "-I", "-X", "utf8", "-m", "zensical", "build", "--strict"],
        cwd=workspace,
        env={**os.environ, "RAYON_NUM_THREADS": "1"},
        check=True,
    )


def export(workspace: Path, brand: Path) -> Path:
    """Only include the pages, scripts, images and fonts that this offline theme uses."""
    result = workspace / "guide"
    for file in (workspace / "site").rglob("*.html"):
        if file.name == "404.html":
            continue
        target = result / file.relative_to(workspace / "site")
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(file, target)
    static = result / "guide"
    static.mkdir()
    for file in (THEME / "guide.js", THEME / "guide.css", workspace / "search.js"):
        shutil.copyfile(file, static / file.name)
    for icon in BRAND_ICONS:
        shutil.copyfile(brand / icon, static / icon)
    for name in WEB_ICONS:
        shutil.copyfile(THEME / name, static / name)
    for pattern in ("*.ttf", "*-OFL.txt"):
        for file in (ASSETS / "fonts").glob(pattern):
            shutil.copyfile(file, static / file.name.replace("[wdth,wght]", ""))
    for name, source, pattern in (
        ("images", ROOT / "docs/images", "*.png"),
        ("icons", ASSETS / "icons", "settings*.svg"),
    ):
        (result / name).mkdir()
        for file in source.glob(pattern):
            shutil.copyfile(file, result / name / file.name)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--python",
        type=Path,
        default=Path(sys.executable),
        help="Optional separate Zensical venv interpreter",
    )
    parser.add_argument("--brand", type=Path, default=ASSETS, help="Folder with the brand SVGs")
    parser.add_argument("--output", type=Path, required=True, help="A new folder outside the tree")
    parser.add_argument("--check", action="store_true", help="Verify a previous build in place")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview-language", choices=PENDING, help="Show current drafts for review")
    mode.add_argument("--release-language", choices=PENDING, help="Require approved important Help")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error("Use an output folder outside the repository")
    language = args.preview_language or args.release_language
    if language:
        important = english_pages()
        trial = inspect_language(language, important)
        if args.release_language:
            trial.require_approval()
        pages = localized_pages(build_pages(), important, trial)
    else:
        pages = build_pages()
    if not args.check:
        if not args.python.is_file():
            parser.error("--python must point to the Zensical interpreter")
        if output.exists():
            parser.error("Choose a new output folder, or use --check")
        with tempfile.TemporaryDirectory(prefix="guide-") as scratch:
            workspace = Path(scratch)
            prepare(workspace, pages, language)
            # Resolving bin/python's symlink on Linux would leave the locked environment.
            generate(workspace, args.python.absolute())
            site = export(workspace, args.brand)
            check_site(site, pages)
            verify_assets(site, pages)
            shutil.copytree(site, output)
    if language and PENDING[language] not in (output / "index.html").read_text("utf8"):
        raise ValueError("Missing English notice on the guide start page")
    counts = check_site(output, pages)
    verify_assets(output, pages)
    print(f"{len(pages)} pages, 0 differences, no broken links. {dict(counts)}")


if __name__ == "__main__":
    main()
