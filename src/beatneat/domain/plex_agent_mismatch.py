"""Whether a Plex artist's agent match names the act its files are by (0.7.97, B).

Example: Plex matched a local artist "The Other Ones" (the Grateful Dead offshoot) to the
Australian-German band of the same name, so its biography, photo and similar artists were another
act's. Plex lists the MusicBrainz id of an agent match among the artist's
external ids (``mbid://<id>``); a tagged file carries its artists' MusicBrainz ids ("MusicBrainz
Album Artist Id", "MusicBrainz Artist Id"). :func:`judge` compares them:

* ``match_confirmed``: a file carries the agent's MusicBrainz id;
* ``mismatch``: at least ``min_files`` files carry one other id, none carries the agent's, and no
  other id competes (``plex_agent_mismatch_min_files``);
* ``mixed``: the files carry several ids and none has a majority of them;
* ``agent_ids_unknown``: Plex lists no MusicBrainz id for the match (nothing to compare);
* ``files_unknown``: fewer than ``min_files`` files carry a MusicBrainz artist id;
* ``not_agent_matched``: the artist has no agent match (a local identity).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

type Verdict = Literal[
    "match_confirmed",
    "mismatch",
    "mixed",
    "agent_ids_unknown",
    "files_unknown",
    "not_agent_matched",
]
VERDICTS: Final[tuple[Verdict, ...]] = (
    "mismatch",
    "mixed",
    "agent_ids_unknown",
    "files_unknown",
    "match_confirmed",
    "not_agent_matched",
)
_HEX: Final = frozenset("0123456789abcdef-")


def musicbrainz_id(value: object) -> str | None:
    """A MusicBrainz id in canonical form (36 lower-case characters), else None."""

    if not isinstance(value, str):
        return None
    text = value.strip().casefold()
    if text.startswith("mbid://"):
        text = text[len("mbid://") :].strip("/")
    if len(text) != 36 or text.count("-") != 4 or not set(text) <= _HEX:
        return None
    return text


@dataclass(frozen=True, slots=True)
class Judgement:
    verdict: Verdict
    agent_ids: tuple[str, ...]
    files_id: str | None
    file_counts: Mapping[str, int]
    reasons: tuple[str, ...]

    def document(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "agent_musicbrainz_ids": list(self.agent_ids),
            "files_musicbrainz_id": self.files_id,
            "files_musicbrainz_ids": dict(self.file_counts),
            "reasons": list(self.reasons),
        }


def judge(
    *,
    agent_matched: bool,
    agent_ids: Iterable[str],
    file_ids: Iterable[Iterable[str]],
    min_files: int,
) -> Judgement:
    """The verdict for one artist (see the module): ``file_ids`` holds, per file read, the
    MusicBrainz artist ids it carries (album-artist ids first, else the artist ids)."""

    agent = tuple(dict.fromkeys(value for item in agent_ids if (value := musicbrainz_id(item))))
    counts: Counter[str] = Counter()
    tagged = 0
    for ids in file_ids:
        clean = {value for item in ids if (value := musicbrainz_id(item))}
        if clean:
            tagged += 1
            counts.update(clean)
    ordered = dict(counts.most_common())
    if not agent_matched:
        return Judgement("not_agent_matched", agent, None, ordered, ("local identity",))
    if any(value in counts for value in agent):
        return Judgement(
            "match_confirmed",
            agent,
            next(value for value in agent if value in counts),
            ordered,
            ("a file carries the agent's MusicBrainz id",),
        )
    if not agent:
        return Judgement(
            "agent_ids_unknown",
            agent,
            next(iter(ordered), None),
            ordered,
            ("Plex lists no MusicBrainz id for the agent match",),
        )
    if tagged < max(1, min_files):
        return Judgement(
            "files_unknown",
            agent,
            next(iter(ordered), None),
            ordered,
            (f"{tagged} file(s) carry a MusicBrainz artist id (at least {min_files} needed)",),
        )
    ranked = counts.most_common(2)
    leader, leading = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0
    if leading >= max(1, min_files) and leading * 2 > tagged and leading > runner_up:
        return Judgement(
            "mismatch",
            agent,
            leader,
            ordered,
            (
                f"{leading} of {tagged} tagged file(s) name MusicBrainz artist {leader}; none "
                "names the agent's",
            ),
        )
    return Judgement(
        "mixed",
        agent,
        None,
        ordered,
        (f"the files name {len(counts)} MusicBrainz artists and none has a majority",),
    )


__all__ = ["VERDICTS", "Judgement", "Verdict", "judge", "musicbrainz_id"]
