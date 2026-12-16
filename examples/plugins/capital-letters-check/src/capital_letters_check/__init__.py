"""Capital Letters Check: titles and album names written all in capitals or all in small letters.

For each track of a batch it reads the title and the album name (never the artist), asks
:func:`capital_letters_check.readable.assess` what to make of each, and

* proposes the readable version into Review, with the reason ("The title is written all in
  capital letters."), when it is sure;
* sends a finding of level ``attention`` and proposes nothing when it is unsure;
* says nothing about the rest.

Options: ``fields`` (titles and albums, titles only, albums only) and ``names`` (more stylised
names, separated by commas, to keep exactly as written).
"""

from __future__ import annotations

from beatneat_plugin import Batch, Host, Plugin, Results

from capital_letters_check.readable import STYLISED_NAMES, assess

PLUGIN = Plugin()
CONTRIBUTION = "capitals"
_FIELDS = {
    "Titles and albums": ("title", "album"),
    "Titles only": ("title",),
    "Albums only": ("album",),
}
_WHAT = {"title": "title", "album": "album name"}


def names_from(option: object) -> tuple[str, ...]:
    """The listed stylised names and the ones the ``names`` option adds."""

    extra = [part.strip() for part in str(option or "").split(",") if part.strip()]
    return (*STYLISED_NAMES, *extra)


@PLUGIN.check(CONTRIBUTION)
def capitals(batch: Batch, results: Results, host: Host) -> None:
    fields = _FIELDS.get(str(batch.options.get("fields", "")), ("title", "album"))
    names = names_from(batch.options.get("names"))
    for done, track in enumerate(batch.tracks, start=1):
        proposal: dict[str, str] = {}
        reasons: list[str] = []
        for name in fields:
            text = track.text(name)
            if not text:
                continue
            outcome = assess(text, names=names, what=_WHAT[name])
            if outcome.verdict == "propose" and outcome.proposal:
                proposal[name] = outcome.proposal
                reasons.append(outcome.reason)
            elif outcome.verdict == "attention":
                results.finding(track, "attention", outcome.reason, field_name=name)
        if proposal:
            results.propose(track, proposal, " ".join(reasons))
        if done % 25 == 0 or done == len(batch.tracks):
            host.progress(done, len(batch.tracks))


__all__ = ["CONTRIBUTION", "PLUGIN", "capitals", "names_from"]
