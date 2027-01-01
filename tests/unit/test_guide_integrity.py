"""A translated Help section must keep the instructions and destinations intact."""

import pytest
from scripts.guide_site.integrity import validate_translation

ENGLISH = """### Album artist

See [album choice](rules.md#albums) and [credits](rules.md#credits).

> [!IMPORTANT]
> Keep `{artist}` and {title}.

1. Choose **Music**.
2. Read the example.

```text
example  --read
```

<a id="album-view"></a>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/night.png">
  <img src="../images/day.png" alt="Album view">
</picture>
"""


def test_labels_headings_alt_text_and_wrapping_can_change() -> None:
    draft = (
        ENGLISH.replace("Album artist", "Artiste de l'album")
        .replace("See [album choice]", "Consultez\n[le choix de l'album]")
        .replace(" and [credits]", " et [les crédits]")
        .replace("Keep `{artist}` and", "Conservez `{artist}` et")
        .replace("Choose **Music**.", "Sélectionnez **Musique**.")
        .replace("Album view", "Vue de l'album")
    )
    validate_translation(ENGLISH, draft)


def test_translated_sentence_can_move_a_link_to_the_front() -> None:
    validate_translation(
        "### Album artist\n\nSee [album choice](rules.md).",
        "### Albuminterpret\n\n[Albumauswahl](rules.md) ansehen.",
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("### Album", "## Album"),
        ("[album choice]", "[]"),
        ("rules.md#albums", "rules.md#missing"),
        ("rules.md#credits", "rules.md#albums"),
        ("!IMPORTANT", "!TIP"),
        ("> Keep `{artist}` and {title}.", ""),
        ("`{artist}`", "`{album}`"),
        ("{title}", "{track}"),
        ("{title}", "{title} {title}"),
        ("1. Choose", "2. Choose"),
        ("example  --read", "example --read"),
        ("album-view", "another-anchor"),
        ("images/day.png", "images/lost.png"),
        ("images/night.png", "images/lost.png"),
        ("Album view", ""),
        ("Album view", 'Album" onload="doSomething()'),
        ("See", "<script>doSomething()</script> See"),
        ("See", '<span style="display:none">See</span>'),
        ("See", "See https://musicbrainz.org/extra"),
        ("See", "See \u202e"),
        ("See", "See &#x202e;"),
        ("See", "See <!-- diagram:review-states:begin -->"),
        ("See", "See <?processing instruction?>"),
        ("See", "See <!DOCTYPE html>"),
        ("See", "See </source>"),
    ],
)
def test_translation_cannot_change_structure_or_instructions(old: str, new: str) -> None:
    assert old in ENGLISH
    with pytest.raises(ValueError):
        validate_translation(ENGLISH, ENGLISH.replace(old, new))


def test_same_links_in_a_different_order_are_rejected() -> None:
    swapped = ENGLISH.replace("#albums", "#other").replace("#credits", "#albums")
    with pytest.raises(ValueError):
        validate_translation(ENGLISH, swapped.replace("#other", "#credits"))


def test_only_mermaid_labels_may_be_translated():
    source = '## Help\n\n```mermaid\nflowchart LR\n  A["Backup<br/>File"]\n  A --> B\n```\n'
    draft = source.replace("Backup", "Kopie").replace("File", "Datei")
    validate_translation(source, draft)
    for bad in ("A --> C", "B --> A", "A --- B", 'click A "text"'):
        with pytest.raises(ValueError):
            validate_translation(source, draft.replace("A --> B", bad))
    for bad in ("<script>", "<img>", "https://example.org", "{other}", '"]\n  C["'):
        with pytest.raises(ValueError):
            validate_translation(source, draft.replace("Kopie", bad))
