from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.settings_captions import group_caption
from beatneat.ui.settings_layout import GROUPS_BY_KEY


def test_server_and_cover_groups_have_their_own_words():
    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            for key, english in (("covers", "Covers and art"), ("plex", "Plex and media servers")):
                assert group_caption(GROUPS_BY_KEY[key]) != english
