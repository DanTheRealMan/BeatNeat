"""Review in a browser's packaged page (0.8.62, T0913): design tokens, fonts, no inline code."""

from __future__ import annotations

import re
from importlib import resources

from beatneat.automation.browser_review.app import packaged_assets, render_shell
from beatneat.ui.theme import THEME_TOKENS

_FOLDER = resources.files("beatneat.assets") / "browser_review"


def _block(css: str, selector: str) -> dict[str, str]:
    start = css.index(selector)
    body = css[css.index("{", start) + 1 : css.index("}", start)]
    return dict(re.findall(r"--([a-z_0-9]+):\s*([^;]+);", body))


def test_the_colours_are_the_design_system_tokens_of_both_themes() -> None:
    css = (_FOLDER / "review.css").read_text(encoding="utf-8")
    dark = _block(css, ':root[data-theme="dark"]')
    light = _block(css, ':root[data-theme="light"]')
    system_light = _block(css, ':root[data-theme="system"]')
    assert dark and light
    for name, value in dark.items():
        assert THEME_TOKENS["midnight"][name].casefold() == value.strip().casefold(), name
    for name, value in light.items():
        assert THEME_TOKENS["light"][name].casefold() == value.strip().casefold(), name
    assert system_light == light
    assert set(dark) == set(light)


def test_the_page_loads_only_its_own_packaged_files() -> None:
    assets = packaged_assets()
    css = assets["review.css"].data.decode("utf-8")
    assert "{{asset:" not in css
    for font in ("IBMPlexSans.ttf", "IBMPlexMono-Regular.ttf", "Barlow-SemiBold.ttf"):
        assert f"/review/assets/{assets[font].name}" in css
    for asset in assets.values():
        text = asset.data.decode("utf-8", "ignore")
        if asset.content_type.startswith(("text/css", "text/javascript")):
            assert "http://" not in text and "https://" not in text, asset.name
            assert "//" not in re.sub(r"/\*.*?\*/|//[^\n]*", "", text).replace("://", ""), (
                asset.name
            )
    for licence in ("Barlow-OFL.txt", "IBMPlexSans-OFL.txt", "IBMPlexMono-OFL.txt"):
        assert b"SIL OPEN FONT LICENSE" in assets[licence].data.upper()


def test_the_shell_has_no_inline_code_and_escapes_its_substitutions() -> None:
    assets = packaged_assets()
    shell = render_shell(
        nonce='"><script>x</script>', theme="midnight", assets=assets, mode="decisions"
    )
    assert "<script>x</script>" not in shell
    assert "&quot;&gt;&lt;script&gt;" in shell
    assert re.findall(r"<script(?![^>]*\ssrc=)", shell) == []
    assert "<style" not in shell
    assert not re.search(r"\son[a-z]+=", shell)
    assert not re.search(r"\sstyle=", shell)
    assert 'data-theme="dark"' in shell
    assert "http://" not in shell and "https://" not in shell


def test_controls_have_names_and_targets() -> None:
    shell = render_shell(nonce="n", theme="light", assets=packaged_assets(), mode="view_only")
    for label in ("Search", "Order"):
        assert f">{label}</label>" in shell
    assert 'role="tablist"' in shell
    assert 'aria-live="polite"' in shell
    assert "Skip to the queue" in shell
    css = (_FOLDER / "review.css").read_text(encoding="utf-8")
    assert "--target: 24px" in css
    assert "prefers-reduced-motion" in css and "forced-colors" in css
