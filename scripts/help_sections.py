"""Refresh the English Help index, review drafts or enforce a language release check."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.guide_site.catalog import PENDING, inspect_language
from scripts.guide_site.sections import INDEX, english_pages, inventory


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true", help="Recount English and refresh digests")
    action.add_argument("--check", action="store_true", help="Check index and report draft gaps")
    action.add_argument("--source", metavar="ID", help="Show the exact English section for review")
    action.add_argument("--release", choices=PENDING, help="Require approval of all important Help")
    parser.add_argument("--details", action="store_true", help="List IDs for each gap")
    args = parser.parse_args()

    pages = english_pages()
    if args.source is not None:
        for parts in pages.values():
            for section in parts:
                if section.key == args.source:
                    print(section.key, section.digest)
                    print(section.markdown, end="")
                    return 0
        parser.error("Unknown Help section ID")
    index = json.dumps(inventory(pages), indent=2) + "\n"
    if args.write:
        INDEX.write_text(index, encoding="utf8", newline="\n")
        return 0

    outdated = not INDEX.is_file() or INDEX.read_text("utf8") != index
    if outdated:
        print("English Help inventory changed. Run scripts/help_sections.py --write.")
    for language in [args.release] if args.release else PENDING:
        trial = inspect_language(language, pages)
        print(trial.summary())
        if args.details:
            for key, issue in trial.issues.items():
                print(f"{language} {issue}: {key}")
        if args.release:
            trial.require_approval()
    return int(outdated)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as error:
        sys.exit(str(error))
