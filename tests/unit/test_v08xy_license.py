"""BeatNeat is licensed under GPL-3.0-or-later (0.8.x, unreleased; part Y8).

The Windows installer bundles Mutagen (GPL-2.0-or-later), so the shipped app already carried GPL
obligations; one license covers the source and the installer (previously MIT).
LICENSE.md is the verbatim GPL-3.0 text, and pyproject, README, the third-party notices, the
Windows version resource and the About box agree.
"""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

from beatneat import LICENSE_NOTICE, LICENSE_SPDX

ROOT = Path(__file__).resolve().parents[2]
# The canonical gnu.org gpl-3.0.txt (674 lines).
GPL3_SHA256 = "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"


def _words(text: str) -> str:
    return " ".join(text.split())


def test_license_md_is_the_gpl3_text() -> None:
    data = (ROOT / "LICENSE.md").read_bytes()
    assert hashlib.sha256(data).hexdigest() == GPL3_SHA256
    assert data.count(b"\n") == 674 and b"\r" not in data
    assert data.lstrip().startswith(b"GNU GENERAL PUBLIC LICENSE")


def test_pyproject_readme_and_notices_agree_on_gpl3_or_later() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert LICENSE_SPDX == "GPL-3.0-or-later"
    assert project["license"] == LICENSE_SPDX
    assert project["license-files"] == ["LICENSE.md"]
    assert not any("License ::" in value for value in project.get("classifiers", []))

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "badge/license-GPL--3.0--or--later" in readme
    section = readme[readme.index("## License") :]
    assert section.startswith("## License\n\nGPL-3.0-or-later; see [LICENSE.md](LICENSE.md).")
    assert _words(LICENSE_NOTICE) in _words(section)
    assert "MIT" not in readme.split("## License", 1)[1].split("Third-party", 1)[0]

    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    own = notices[notices.index("## BeatNeat") :]
    assert "GPL-3.0-or-later" in own and _words(LICENSE_NOTICE) in _words(own)
    assert "licensed under the MIT License; see" not in notices

    resource = (ROOT / "packaging/windows/version_info.txt").read_text(encoding="utf-8")
    assert "'LegalCopyright', 'Copyright (C) 2026 DanTheRealMan. GPL-3.0-or-later'" in resource
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "inbound = outbound" in contributing and "GPL-3.0-or-later" in contributing


def test_the_notice_names_the_chosen_license() -> None:
    assert LICENSE_NOTICE.startswith("Copyright (C) 2026 DanTheRealMan. BeatNeat is free software")
    assert "either version 3 of the License, or (at your option) any later version" in (
        LICENSE_NOTICE
    )
    assert "WITHOUT ANY WARRANTY" in LICENSE_NOTICE
