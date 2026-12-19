# Third-party notices

BeatNeat is distributed with open-source Python and Qt components. This page summarizes the major
ones and their licenses. The packaged Windows build includes the exact upstream license and notice
files of each bundled distribution in its `licenses/` directory; those files control where this
summary and an upstream license differ.

## Runtime components

| Component | License family | Project |
|---|---|---|
| Alembic, SQLAlchemy | MIT | <https://www.sqlalchemy.org/> |
| FastAPI | MIT | <https://github.com/fastapi/fastapi> |
| Starlette | BSD-3-Clause | <https://github.com/Kludex/starlette> |
| Uvicorn | BSD-3-Clause | <https://uvicorn.dev/> |
| httpx2 | BSD-3-Clause | <https://github.com/pydantic/httpx2> |
| keyring | MIT | <https://github.com/jaraco/keyring> |
| MCP Python SDK | MIT | <https://modelcontextprotocol.io/> |
| Mutagen | GPL-2.0-or-later | <https://github.com/quodlibet/mutagen> |
| Pillow | MIT-CMU | <https://python-pillow.org/> |
| platformdirs | MIT | <https://github.com/tox-dev/platformdirs> |
| Pydantic and pydantic-settings | MIT | <https://github.com/pydantic/pydantic> |
| pysqlite3 (the bundled SQLite driver) | zlib/libpng (pysqlite) | <https://github.com/coleifer/pysqlite3> |
| SQLite (statically linked into pysqlite3's wheels) | Public domain | <https://sqlite.org/copyright.html> |
| PySide6 / Qt for Python | LGPL-3.0-only, GPL-2.0-only or GPL-3.0-only | <https://doc.qt.io/qtforpython-6/> |
| Send2Trash | BSD-3-Clause | <https://github.com/arsenetar/send2trash> |
| structlog | Apache-2.0 or MIT | <https://www.structlog.org/> |
| CPython | Python Software Foundation License | <https://www.python.org/> |

## Included data

`src/beatneat/audio/aac_huffman_tables.py` holds the MPEG-4 AAC Huffman codebooks and scale
factor band offsets of ISO/IEC 14496-3, copied unchanged from FFmpeg's `libavcodec/aactab.c` at
FFmpeg commit `73de9781b6319e0051249b73e7d9b4c09451edf2` by `scripts/aac_huffman_tables.py`.
That file is under the GNU Lesser General Public License, version 2.1 or later, which allows its
use in a GPL-3.0-or-later work. Copyright (c) 2005-2006 Oded Shimon and (c) 2006-2007 Maxim
Gavrilov, part of FFmpeg (<https://ffmpeg.org/>). The tables let lossless AAC gain find each
frame's global gain; BeatNeat does not include FFmpeg's code.

## Bundled fonts

The desktop application bundles three font families under `src/beatneat/assets/fonts/`, each
under the SIL Open Font License, Version 1.1, with its licence text beside the font files (the
folder's `README.md` lists the files and their sizes):

| Font | Shipped files | License | Project |
|---|---|---|---|
| Barlow (SemiBold) | `Barlow-SemiBold.ttf`, `Barlow-OFL.txt` | SIL Open Font License 1.1; Copyright 2017 The Barlow Project Authors (https://github.com/jpt/barlow) | <https://github.com/jpt/barlow> |
| IBM Plex Sans | `IBMPlexSans[wdth,wght].ttf` (variable font), `IBMPlexSans-OFL.txt` | SIL Open Font License 1.1; Copyright © 2017 IBM Corp. with Reserved Font Name "Plex" | <https://github.com/IBM/plex> |
| IBM Plex Mono | `IBMPlexMono-Regular.ttf`, `IBMPlexMono-SemiBold.ttf`, `IBMPlexMono-OFL.txt` | SIL Open Font License 1.1; Copyright © 2017 IBM Corp. with Reserved Font Name "Plex" | <https://github.com/IBM/plex> |

The fonts are distributed unmodified, so IBM Plex keeps its Reserved Font Name "Plex"; the licence
texts travel with them in the wheel and in the Windows build. When a font file is absent the
application uses the Windows fonts Bahnschrift, Segoe UI and Cascadia Mono instead, which are not
bundled.

## Optional add-ons

The optional speech-recognition add-on (`uv sync --frozen --extra speech`) installs faster-whisper
(MIT, <https://github.com/SYSTRAN/faster-whisper>) and PyAV (BSD-3-Clause,
<https://github.com/PyAV-Org/PyAV>) and their dependencies. It is not part of a default
installation.

The optional local Mood add-on uses CPU PyTorch (BSD-3-Clause), Hugging Face Transformers
(Apache-2.0) and ONNX Runtime (MIT). Setup downloads and verifies the pinned LAION CLAP checkpoint
(Apache-2.0) and Essentia weights from the Music Technology Group, Universitat Pompeu Fabra.
Essentia models: Creative Commons Attribution-NonCommercial (the model page says BY-NC-SA 4.0;
the licence file names BY-NC-ND 4.0). Downloaded unmodified from upstream; not redistributed by
BeatNeat. The DEAM corpus used for the non-commercial benchmark is CC BY-NC.
[PyTorch licence](https://github.com/pytorch/pytorch/blob/v2.15.0/LICENSE)
[Transformers licence](https://github.com/huggingface/transformers/blob/v5.27.1/LICENSE)
[ONNX Runtime licence](https://github.com/microsoft/onnxruntime/blob/main/LICENSE)
[CLAP checkpoint licence](https://huggingface.co/laion/clap-htsat-unfused/tree/79b58ed25fc00386262a2bea4b19fd21dc4310a0)
[Essentia model page](https://essentia.upf.edu/models.html)
[Essentia licence file](https://essentia.upf.edu/models/LICENSE)
[DEAM dataset licence](https://cvml.unige.ch/databases/DEAM/)

## Build tools

PyInstaller is a build tool distributed under GPL-2.0-or-later with a bootloader exception; the
exception permits distributing the generated executable under the application's own terms.

Playwright for Python 1.66.0 (Apache-2.0) drives headless browsers in the test-only
`browser-tests` dependency group (Review in a browser). It is never installed with BeatNeat,
and no browser build ships with it or is kept in the repository: its pinned Chromium is
160.0.8195.19 (revision 1259) and its Firefox 162.0, provisioned outside the repository, or the
installed Microsoft Edge or Google Chrome.

## External programs

Chromaprint's `fpcalc` is intentionally **not bundled**. BeatNeat discovers a separately
installed copy that you select or that is on `PATH`; its license and installation remain
independent of the BeatNeat installer. The same applies to ffmpeg, which is also not bundled
and is used only when you install it.

## BeatNeat

BeatNeat itself is licensed under the GNU General Public License, version 3 or (at your option)
any later version (GPL-3.0-or-later); see `LICENSE.md`. Versions before 0.8.29, including the
v0.2.0 release, were published under the MIT License.

Copyright (C) 2026 DanTheRealMan. BeatNeat is free software: you can redistribute it and/or
modify it under the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version. It is
distributed WITHOUT ANY WARRANTY; see the GNU General Public License for details.

The components above are compatible with GPL-3.0-or-later: Mutagen (GPL-2.0-or-later) may be used
under a later GPL version, PySide6 and Qt are used under the LGPL-3.0, FFmpeg's AAC tables
(LGPL-2.1-or-later) may be used under the GPL, and the permissive licenses (MIT, BSD, Apache-2.0,
the PSF license, MIT-CMU) allow inclusion in a GPL-3.0 work. Chromaprint's
`fpcalc` and ffmpeg stay unbundled: each is installed separately under its own license.

## See also

- [LICENSE.md](LICENSE.md): BeatNeat's own license, the GNU GPL version 3 or later.
- [Security policy](SECURITY.md): how secrets are handled and how to report a vulnerability.
