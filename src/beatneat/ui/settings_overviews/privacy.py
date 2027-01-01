"""Only allow-listed labels and switches reach this view. Never render a saved string."""

from beatneat.config import UserSettings
from beatneat.domain.assistant import provider_label
from beatneat.providers.outgoing import SERVICES
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews.row import Row, state


def _provider(key: str) -> str:
    if key == "openai_compatible":
        return msg.CUSTOM()
    if key in {"ollama", "lm_studio"}:
        return provider_label(key).partition(" (")[0]
    return provider_label(key)


def rows(s: UserSettings) -> tuple[Row, ...]:
    def allowed(service: str) -> str:
        return state(SERVICES[service].off(s) is None)

    assistant = s.assistant_enabled and s.assistant_provider != "none"
    names = assistant and s.assistant_privacy == "tags_and_paths"
    report = s.ai_research_report_provider != "off"
    browser = s.browser_review_mode != "off"
    decisions = s.browser_review_mode == "decisions"
    verify = s.browser_review_apply_verification
    apply = decisions and s.browser_review_apply_enabled and verify != "disabled"
    jriver = s.media_server_jriver.enabled
    kodi = any(device.enabled for device in s.media_server_kodi)
    mode = {"off": msg.BROWSER_OFF, "view_only": msg.VIEW_ONLY, "decisions": msg.DECISIONS}
    verification = {
        "disabled": msg.OFF,
        "hello": msg.HELLO,
        "desktop": msg.VERIFY_DESKTOP,
        "no_check": msg.NO_CHECK,
    }
    sources = (
        ("musicbrainz_enabled", "musicbrainz", "MusicBrainz"),
        ("wikidata_release_corroboration_enabled", "wikidata_releases", "Wikidata"),
        ("discogs_search_enabled", "discogs_search", "Discogs"),
        ("deezer_enabled", "deezer", "Deezer"),
        ("fanarttv_enabled", "fanarttv", "Fanart.tv"),
        ("theaudiodb_enabled", "theaudiodb", "TheAudioDB"),
        ("lastfm_enabled", "lastfm", "Last.fm"),
        ("brave_image_search_enabled", "brave", "Brave Search"),
        ("research_live_music_archive", "internet_archive", "Live Music Archive"),
    )
    return (
        Row("", msg.OVERVIEW_SCOPE()),
        Row("online_lookup_enabled", msg.OVERVIEW_LOOKUP(state=state(s.online_lookup_enabled))),
        Row("commercial_recognition", msg.RECOGNITION(state=allowed("audd"))),
        Row("acoustid_enabled", msg.ACOUSTID(state=allowed("acoustid"))),
        Row(
            "assistant_provider",
            msg.ASSISTANT(name=_provider(s.assistant_provider))
            if assistant
            else msg.ASSISTANT_OFF(),
        ),
        Row("assistant_privacy", msg.NAMES(state=state(names))),
        Row(
            "assistant_send_full_folder_paths",
            msg.PATHS(state=state(names and s.assistant_send_full_folder_paths)),
        ),
        Row(
            "ai_research_report_provider",
            msg.AI_REPORT(name=_provider(s.ai_research_report_provider) if report else msg.OFF()),
        ),
        Row(
            "ai_research_report_sends",
            msg.AI_NAMES(state=state(report and s.ai_research_report_sends == "tags_and_names")),
        ),
        Row(
            "ai_cover_reading_provider",
            msg.AI_IMAGE(
                name=_provider(s.ai_cover_reading_provider)
                if s.ai_cover_reading_provider != "off"
                else msg.OFF()
            ),
        ),
        Row("plex_enabled", msg.PLEX_DATA(state=state(s.plex_enabled))),
        Row("media_server_jriver", msg.PLAYER_DATA(name="JRiver", state=state(jriver))),
        Row(
            "jriver_update_mode",
            msg.PLAYER_APPLY(
                name="JRiver", state=state(jriver and s.jriver_update_mode == "with_apply")
            ),
        ),
        Row("media_server_kodi", msg.PLAYER_DATA(name="Kodi", state=state(kodi))),
        Row(
            "kodi_update_mode",
            msg.PLAYER_APPLY(name="Kodi", state=state(kodi and s.kodi_update_mode == "with_apply")),
        ),
        Row(
            "jriver_history_to_carry",
            msg.PLAYER_FIELDS(
                state=state(jriver and s.jriver_history_to_carry == "also_own_fields")
            ),
            True,
        ),
        Row(
            "kodi_carry_history",
            msg.PRIVACY_KODI_HISTORY(state=state(kodi and s.kodi_carry_history == "carry")),
            True,
        ),
        Row("", msg.ACCESS()),
        Row("browser_review_mode", mode[s.browser_review_mode]()),
        Row("browser_review_apply_enabled", msg.OVERVIEW_APPLY(state=state(apply))),
        Row(
            "browser_review_job_controls",
            msg.BROWSER_JOBS(state=state(decisions and s.browser_review_job_controls)),
        ),
        Row(
            "browser_review_full_paths",
            msg.BROWSER_PATHS(state=state(browser and s.browser_review_full_paths)),
        ),
        Row(
            "browser_review_cover_thumbnails",
            msg.BROWSER_COVERS(state=state(browser and s.browser_review_cover_thumbnails)),
        ),
        Row("plugins_allowed", msg.PLUGINS(state=state(s.plugins_allowed == "reviewed"))),
        Row("", msg.PLUGIN_GRANTS(), control="pluginsInstalledList"),
        Row("assistant_enabled", msg.ASSISTANT_SHOW(state=state(s.assistant_enabled)), True),
        Row(
            "browser_review_apply_verification",
            msg.VERIFICATION(action=verification[verify]()),
            True,
        ),
        Row(
            "automation_token_file_enabled",
            msg.FULL(state=state(s.automation_token_file_enabled)),
            True,
        ),
        Row(
            "automation_playback_token_enabled",
            msg.PLAYBACK(state=state(s.automation_playback_token_enabled)),
            True,
        ),
        Row(
            "plugin_automation_installs",
            msg.INSTALLS(state=state(s.plugin_automation_installs)),
            True,
        ),
        Row("plugins_developer_mode", msg.PLUGIN_DEV(state=state(s.plugins_developer_mode)), True),
        Row("genre_lastfm_tags", msg.GENRES(name="Last.fm", state=allowed("lastfm_tags")), True),
        Row(
            "genre_discogs_styles",
            msg.GENRES(name="Discogs", state=allowed("discogs_styles")),
            True,
        ),
        Row(
            "acoustid_contributions_enabled",
            msg.CONTRIBUTIONS(state=allowed("acoustid_contribution")),
            True,
        ),
        Row(
            "lyrics_lookup",
            msg.SOURCE(
                name="LRCLIB", state=state(s.online_lookup_enabled and s.lyrics_lookup != "off")
            ),
            True,
        ),
        *(
            Row(field, msg.SOURCE(name=name, state=allowed(service)), True)
            for field, service, name in sources
        ),
    )
