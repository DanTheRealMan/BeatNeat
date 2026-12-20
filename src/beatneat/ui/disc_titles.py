"""Disc title additions and reasons in the existing Apply confirmation."""

from collections.abc import Sequence

from beatneat.application.mutation_plan import MutationManifest
from beatneat.domain.disc_titles import DiscTitlePlan
from beatneat.ui import review_messages as words


def changes_disc_title(manifest: MutationManifest) -> bool:
    plan = manifest.managed_values.disc_title
    return plan is not None and plan.changes


def disc_title_note(plan: DiscTitlePlan, disc: int | None = None) -> str:
    if plan.release_id is not None:
        return words.DISC_TITLE_SOURCE(release=plan.release_id)
    if plan.previous is not None:
        return words.DISC_TITLE_CLEARED()
    if plan.status in {"needs_research", "untitled"} and disc is not None:
        return words.DISC_TITLE_UNTITLED(disc=disc)
    return {
        "present": words.DISC_TITLE_PRESENT,
        "protected": words.DISC_TITLE_PROTECTED,
        "incomplete": words.DISC_TITLE_NEEDS_RESEARCH,
        "unsupported": words.DISC_TITLE_UNSUPPORTED,
    }.get(plan.status, words.DISC_TITLE_MISMATCH)()


def disc_title_summary(manifests: Sequence[MutationManifest]) -> str:
    plans = [plan for m in manifests if (plan := m.managed_values.disc_title) is not None]
    added = sum(p.title is not None for p in plans)
    cleared = sum(p.title is None and p.previous is not None for p in plans)
    skipped = len(plans) - added - cleared
    note = " " + words.DISC_TITLE_SUMMARY(n=added) if added else ""
    if cleared and len(plans) == 1:
        note += " " + words.DISC_TITLE_CLEARED()
    if skipped:
        note += " " + (
            disc_title_note(plans[0], manifests[0].managed_values.disc_number)
            if len(manifests) == 1
            else words.DISC_TITLE_SKIPS(n=skipped)
        )
    return note


def disc_title_details(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    """Name each skipped file under How this is done, outside the list of changes."""
    if len(manifests) < 2:
        return ()
    return tuple(
        f"{m.source.path.name} · {disc_title_note(plan, m.managed_values.disc_number)}"
        for m in manifests
        if (plan := m.managed_values.disc_title) is not None and plan.title is None
    )
