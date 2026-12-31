"""BeatNeat package.

The package intentionally keeps import-time behavior side-effect free. Application services,
database connections, and Qt objects are created only by explicit bootstrap functions.
"""

APP_NAME = "BeatNeat"
# Stable for the installer (standard library only), credentials and history.
DATA_FOLDER_NAME = "MP3 Cleaner"
__version__ = "0.9.10"
# Empty since 0.9.2: the beta has ended. A new preview sets a label here and runs
# scripts/release_labels.py --write.
RELEASE_STAGE = ""
RELEASE_ADVICE = (
    "Try BeatNeat on a copy of a few songs first and include the report for help "
    "if you encounter a problem."
)
# 0.8.x (unreleased; part Y8): the license (previously MIT) and the notice the
# README, the About box and the installer state (LICENSE.md holds the GPL-3.0 text).
LICENSE_SPDX = "GPL-3.0-or-later"
LICENSE_NOTICE = (
    "Copyright (C) 2026 DanTheRealMan. BeatNeat is free software: you can redistribute it "
    "and/or modify it under the terms of the GNU General Public License as published by the Free "
    "Software Foundation, either version 3 of the License, or (at your option) any later "
    "version. It is distributed WITHOUT ANY WARRANTY; see the GNU General Public License for "
    "details."
)

__all__ = [
    "APP_NAME",
    "DATA_FOLDER_NAME",
    "LICENSE_NOTICE",
    "LICENSE_SPDX",
    "RELEASE_ADVICE",
    "RELEASE_STAGE",
    "__version__",
]
