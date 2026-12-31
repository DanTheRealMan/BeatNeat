"""Names for the file checks that can repair or rename individual copies."""

import ntpath
from collections.abc import Iterable
from pathlib import PureWindowsPath


def copy_labels(paths: Iterable[str]) -> dict[str, str]:
    """Include the differing folder for names repeated in the original check.

    Keep the label even when a filter or a question shows just one of the copies.
    The full path remains the row key and the only input to a preview.
    """

    first: dict[str, str] = {}
    groups: dict[str, list[str]] = {}
    for path in paths:
        name = ntpath.basename(path).casefold()
        if name in first:
            groups.setdefault(name, [first[name]]).append(path)
        else:
            first[name] = path
    labels: dict[str, str] = {}
    for group in groups.values():
        parts = [PureWindowsPath(path).parts for path in group]
        depth = 2
        longest = max(map(len, parts))
        while depth < longest:
            ends = {tuple(piece.casefold() for piece in item[-depth:]) for item in parts}
            if len(ends) == len(parts):
                break
            depth += 1
        for path, item in zip(group, parts, strict=True):
            labels[path] = str(PureWindowsPath(*item[-depth:]))
    return labels
