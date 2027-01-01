"""Decide only optional desktop questions. Never issue or cache write authority."""

from beatneat.config import UserSettings


def immediate_apply(settings: UserSettings) -> bool:
    """Legacy Apply, Rename and their queue are available only under individual settings."""
    return settings.write_confirmation_policy == "current" and settings.apply_changes_immediately


def ask_about_cover(settings: UserSettings) -> bool:
    return settings.write_confirmation_policy != "current" or settings.confirm_artwork_replacement


def ask_about_resume(settings: UserSettings) -> bool:
    return settings.write_confirmation_policy != "current" or settings.confirm_full_auto_processing


def click_can_confirm_tags(settings: UserSettings, *, bulk: bool) -> bool:
    policy = settings.write_confirmation_policy
    return policy == "approved" or (policy == "significant" and not bulk)


def ask_about_apply(
    settings: UserSettings,
    *,
    unchanged: bool,
    bulk: bool,
    retained: bool,
    changed_scope: bool,
    warnings: bool,
) -> bool:
    """Called after mandatory questions. Only the original manual approval may suffice."""
    policy = settings.write_confirmation_policy
    if policy == "current":
        return not immediate_apply(settings)
    if not unchanged or not retained or changed_scope or warnings:
        return True
    return not click_can_confirm_tags(settings, bulk=bulk)
