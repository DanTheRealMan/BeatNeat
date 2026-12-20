"""Optional facts to retain on a requested MusicBrainz page. No background refresh."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResearchFields:
    """A gateway outside Identify or Deep Research keeps the ordinary cache policy."""

    disc_titles: bool = False
    sort_names: bool = False

    @classmethod
    def from_settings(cls, settings: object) -> "ResearchFields":
        return cls(
            disc_titles=getattr(settings, "fill_missing_disc_titles", False) is True,
            sort_names=getattr(settings, "fill_missing_sort_names", False) is True,
        )
