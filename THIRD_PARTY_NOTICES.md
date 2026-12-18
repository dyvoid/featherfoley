# Third-Party Notices

FeatherFoley's own code is under the [MIT License](LICENSE). It builds on the open source work
below, which keeps its own licenses. This file is the place for license notices and credits, so it
names each project by its real name.

## Included in this repository

| Work | Where | License | Copyright and license text |
|---|---|---|---|
| [Geist](https://github.com/vercel/geist-font) font | `web/public/fonts/` | SIL Open Font License 1.1 | The Geist Project Authors; `OFL-geist.txt` |
| [Familjen Grotesk](https://github.com/Familjen-Sthlm/Familjen-Grotesk) font | `web/public/fonts/` | SIL Open Font License 1.1 | The Familjen Grotesk Project Authors; `OFL-familjengrotesk.txt` |
| [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) font | `web/public/fonts/` | SIL Open Font License 1.1 | The JetBrains Mono Project Authors; `OFL-jetbrainsmono.txt` |
| [Impeccable](https://github.com/pbakaus/impeccable) design skill (development tooling, not part of the app) | `.github/skills/impeccable/` | Apache License 2.0 | Paul Bakaus; `LICENSE` and the upstream `NOTICE.md` beside it, which credits the third-party work Impeccable itself includes |
| [modern-screenshot](https://github.com/qq15725/modern-screenshot), bundled by Impeccable | `.github/skills/impeccable/scripts/` | MIT | wxm; `modern-screenshot.LICENSE` |

## Installed or downloaded at setup

The launcher installs these from PyPI, npm and Hugging Face; this repository does not ship them.
Each installed package carries its own license text.

### ffmpeg

Decoding and encoding run [FFmpeg](https://ffmpeg.org) as a separate program. The executable comes
with [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) (BSD-2-Clause), which packages
upstream FFmpeg builds configured with `--enable-gpl --enable-version3`, so the executable is under
the **GNU General Public License v3**. imageio-ffmpeg records which upstream builds it packages in
`tools/ffmpeg-sources.json` in its repository; FFmpeg's source is at
[ffmpeg.org/download](https://ffmpeg.org/download.html) and its licensing terms at
[ffmpeg.org/legal](https://ffmpeg.org/legal.html).

Anyone who distributes FeatherFoley with that executable included (an installer, a bundled
environment) must ship the GPL v3 text with it and the complete source of that exact build, or a
written offer for it. [ADR 0012](docs/adr/0012-bundled-ffmpeg.md) explains why this stays a separate
program and does not affect the license of FeatherFoley's own code.

### CLAP model

Search uses LAION's [`laion/larger_clap_general`](https://huggingface.co/laion/larger_clap_general)
audio-text model (Apache License 2.0), downloaded from Hugging Face on first run. It comes from:

> Yusong Wu, Ke Chen, Tianyu Zhang, Yuchen Hui, Taylor Berg-Kirkpatrick, Shlomo Dubnov.
> "Large-scale Contrastive Language-Audio Pretraining with Feature Fusion and Keyword-to-Caption
> Augmentation." ICASSP 2023. [arXiv:2211.06687](https://arxiv.org/abs/2211.06687)

### Python packages

| Package | Used for | License |
|---|---|---|
| [PyTorch](https://pytorch.org) | Running the CLAP model | BSD-3-Clause, with bundled parts under their own permissive licenses |
| [Transformers](https://github.com/huggingface/transformers) | Loading the CLAP model | Apache 2.0 |
| [LanceDB](https://github.com/lancedb/lancedb) | Vector and full-text index | Apache 2.0 |
| [PyArrow](https://arrow.apache.org) | Table storage | Apache 2.0 |
| [NumPy](https://numpy.org), [SciPy](https://scipy.org) | Signal processing | BSD-3-Clause |
| [soundfile](https://github.com/bastibe/python-soundfile) | Reading WAV, FLAC and AIFF | BSD-3-Clause; its wheels include [libsndfile](https://libsndfile.github.io/libsndfile/) (LGPL 2.1), loaded as a replaceable shared library |
| [pyloudnorm](https://github.com/csteinmetz1/pyloudnorm) | Loudness measurement | MIT |
| [tinytag](https://github.com/tinytag/tinytag) | Reading audio metadata | MIT |
| [Pillow](https://python-pillow.github.io) | Encoding the PNG pictures of sounds (`picture`) | MIT-CMU; its wheels include image libraries (libpng, zlib, FreeType and others) under their own permissive licenses |
| [FastAPI](https://fastapi.tiangolo.com), [Uvicorn](https://www.uvicorn.org) | HTTP server | MIT, BSD-3-Clause |
| [Pydantic](https://docs.pydantic.dev) | Config and API models | MIT |
| [PyYAML](https://pyyaml.org) | Reading evaluation query files | MIT |
| [python-multipart](https://github.com/Kludex/python-multipart) | File uploads to the HTTP server | Apache 2.0 |
| [Typer](https://typer.tiangolo.com), [Rich](https://github.com/Textualize/rich) | Command line | MIT |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP server | MIT |

The full list, including indirect dependencies, is in `uv.lock`.

### Web packages

| Package | Used for | License |
|---|---|---|
| [React](https://react.dev) | Web UI | MIT |
| [Lucide](https://lucide.dev) | Icons | ISC; the icons Lucide derives from [Feather](https://github.com/feathericons/feather) are MIT, Copyright Cole Bemis |
| [Vite](https://vite.dev) | Building the web UI | MIT |

The full list is in `web/package-lock.json`.
