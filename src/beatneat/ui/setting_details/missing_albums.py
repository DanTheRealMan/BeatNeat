"""Explanations of the Missing albums report's settings (0.8.61): Settings > Identification and
research > Research.

The report (Tools > Missing albums, ``library.missing_albums.report``) lists the release groups
MusicBrainz knows for an artist that the Library lacks. These settings give its defaults: the
release types it lists, whether it keeps to official releases, and whether an unmatched album
counts by its title. A run can choose otherwise for itself.
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, off, on

_READ_ONLY = (
    "The report only reads. It never downloads music, never writes a file, a tag or a Library "
    "record, and its export is a CSV file you save yourself."
)

DETAILS: dict[str, SettingDetails] = {
    "missing_albums_types": SettingDetails(
        decides=(
            "A run that names no types of its own (Tools > Missing albums, or an automation "
            "run) lists albums and EPs, albums alone, those with live albums and compilations, "
            "or every release type. "
            "Each release group MusicBrainz lists for the artist gets one type. An interview, "
            "spoken word, an audiobook or audio drama, a demo, a DJ-mix, a mixtape, a remix or "
            "a field recording is Other. An album MusicBrainz marks Live or Compilation is Live "
            "or a Compilation; a live EP stays an EP and a live single a single. Everything "
            "else is an Album, an EP or a Single by its main type (a soundtrack album is an "
            "album), and Other when it has none of those (a broadcast). The report groups its "
            "rows by these types."
        ),
        options=(
            choice(
                "albums_and_eps",
                "Albums and EPs · Recommended",
                "Albums and EPs are listed; singles, live albums, compilations and other "
                "releases (interviews, audiobooks, DJ-mixes) are left out.",
            ),
            choice(
                "albums",
                "Albums only",
                "Only albums are listed: no live album, compilation or EP.",
            ),
            choice(
                "albums_eps_live_compilations",
                "Albums, EPs, live albums and compilations",
                "Live albums and compilations are listed too; singles and other releases are "
                "left out.",
            ),
            choice(
                "all",
                "Every release type",
                "Singles and other releases are listed too. A long career can list hundreds of "
                "singles.",
            ),
        ),
        default=(
            "Albums and EPs: they are what most people mean by a missing album, and most "
            "singles are on an album already."
        ),
        example=(
            "An artist with 9 albums, 3 EPs, 40 singles and 2 live albums on MusicBrainz, of "
            "which your Library has 7 albums: Albums and EPs lists 2 albums and 3 EPs; Every "
            "release type also lists the singles and the live albums you lack."
        ),
        interactions=(
            "Missing albums: official releases only and the run's year range narrow the list "
            "further. The Tools page's Release types box "
            "starts from this choice."
        ),
        when_to_change=(
            "Choose Every release type to collect singles, or Albums, EPs, live albums and "
            "compilations if you keep live albums and best-ofs."
        ),
        safety=_READ_ONLY,
    ),
    "missing_albums_official_only": SettingDetails(
        decides=(
            "On, the report reads the artist's discography as MusicBrainz shows it by default, "
            "without the release groups whose releases are all bootlegs, promotions or "
            "pseudo-releases; off, it reads every release group. A run can choose otherwise."
        ),
        options=(
            on(
                "The release groups of MusicBrainz's default discography are read and listed: "
                "a release group whose releases are all bootlegs, promotions or pseudo-releases "
                "is left out."
            ),
            off("Every release group is listed, bootlegs and promotional releases too."),
        ),
        default=(
            "On: bootlegs and promotions are seldom what you want to find, and some artists "
            "have hundreds of them."
        ),
        example=(
            "An artist with 12 official albums and 30 bootleg concert recordings: on, the report "
            "compares the 12 albums with your Library; off, it lists the bootlegs as missing "
            "too."
        ),
        interactions=(
            "The pages MusicBrainz sends differ for each choice, so the first run with the "
            "other choice reads the discography again (then it comes from the cache). Missing "
            "albums: release types still applies."
        ),
        when_to_change="Turn it off if you collect bootlegs or promotional releases.",
        safety=_READ_ONLY,
    ),
    "missing_albums_title_match": SettingDetails(
        decides=(
            "Whether an album of the artist whose files are not matched to MusicBrainz counts "
            "as a release group with the same title. A matched file always counts by its "
            "release group: its applied MusicBrainz candidate, or the approved selection of its "
            "current research, names it. Titles are compared normalized: case, accents, "
            'spacing, punctuation, "&" for "and", a leading "The" and a trailing qualifier '
            'such as "(Remastered)" or "(Deluxe Edition)" are ignored. Each album counts as one '
            "release group of its title: the one of the kind its track count suggests (1 to 3 "
            "tracks a single, 4 to 6 an EP, more an album), then the one first released nearest "
            "the album's year. The other release groups of the title stay missing, and the "
            "report names your album beside them. A run can choose otherwise."
        ),
        options=(
            on(
                "An unmatched album of the artist named like a release group puts one release "
                "group of that title in your Library; the report says it matched by title."
            ),
            off(
                "Only matched files count, so an album you have that was never identified is "
                "listed as missing."
            ),
        ),
        default=(
            "On: many albums in a library were never identified, and listing them as missing "
            "would make the report noisy."
        ),
        example=(
            'Your files of "Glasshouse (Remastered)" by the artist, 11 tracks, have no '
            'MusicBrainz match. With the title match on, the album "Glasshouse" is in your '
            'Library (by title) and its single "Glasshouse" stays missing; if you had only the '
            "2-track single, the single would count and the album stay missing. Off, both are "
            "listed as missing until you identify the files."
        ),
        interactions=(
            "The artist's albums are the Library's albums whose album artist, or track artist "
            "without one, is the artist, as the Albums view groups them. The title match weighs "
            "every release group read, also those the run's types leave out."
        ),
        when_to_change=(
            "Turn it off when your library is identified and you want only proven matches to count."
        ),
        safety=_READ_ONLY,
    ),
}
