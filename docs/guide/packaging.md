# Building the packages

`make.bat` (Windows) and `Makefile` (macOS, Linux) at the top of the repository run the
same jobs, all in `packaging/make.py`. On Windows type `make <job> [platform]` in a Command
Prompt at the checkout (`.\make` in PowerShell); elsewhere `make <job> [TARGET=platform]`.
`make help` lists them.

## Once per computer

You need Python 3.11 or newer (from python.org on Windows; the `py` launcher is found) and,
for the Windows installer, Inno Setup 6:

```
winget install JRSoftware.InnoSetup
make setup
```

`make setup` makes `.venv` in the checkout with the engine, ruff, pytest, PySide6 and
pytest-qt. Every later job uses that `.venv` on its own.

## Build an installer

```
make check          # ruff and every test: the same gate as a commit
make installer      # the installer for this computer, into build\installers
make smoke          # install-free smoke test of what was just built
```

| On | `make installer` writes |
|---|---|
| Windows | `build\installers\TikManager5-<version>-win-x64-setup.exe` and its `.sha256` |
| Mac (Apple silicon) | `build/installers/TikManager5-<version>-osx-arm64.dmg` and its `.sha256` |
| Mac (Intel) | `build/installers/TikManager5-<version>-osx-x64.dmg`; on Apple silicon, `make installer TARGET=osx-x64` |
| Linux | `build/installers/tik-manager5-<version>-linux-x64.tar.gz` and its `.sha256` |

The first run downloads the pinned Python (python-build-standalone) and PySide6 into
`build/` and checks their SHA-256 against `packaging/python-pins.json`; later runs reuse
them. The engine wheel and the install folder are rebuilt every time. A Windows installer
is built on Windows and a `.dmg` on a Mac; the Linux tarball builds anywhere.

`make release` does `check`, `installer`, `server` and `smoke` in one go: the files to hand
out are then in `build/installers` (artists) and `build/server` (the relay and gateway, for
a studio's server; never give it to artists).

`make smoke` runs `packaging/smoke.py` against `build/stage-<platform>`, the folder the
installer packs: `tik --version`, a new project, a first save and publish through the
bridge, `tik verify`, the sidecar, the hub's off-screen `--smoke` and `tik dcc list`. Its
transcript is `build/smoke-<platform>.txt`. On a Linux server without a desktop, Qt needs
`libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3` for the hub step.

## The version

`src/tik_manager5/__init__.py` holds the one version stamp (`__version__ = "5.0.0.dev0"`).
Change it there before a beta build: the wheel, the file names and the Windows version info
all read it. `make version` prints it. For a beta use `5.0.0b1`, `5.0.0b2`...

## Signing

Builds made with `make` are unsigned (Windows SmartScreen and macOS Gatekeeper warn once;
[the beta page](beta-testers.md) tells testers what to click). On a Mac,
`MACOS_SIGN_IDENTITY="Developer ID Application: ..."` signs with your certificate instead of
ad hoc; notarizing stays in the CI workflow. Code signing is tracked as TM5-53.

## Every job

| Job | What it does |
|---|---|
| `setup` | `.venv` with the engine (editable), dev tools, PySide6 and pytest-qt |
| `check` | `lint` then `test` |
| `lint` | `ruff check .` and `ruff format --check .` |
| `format` | `ruff format .` and `ruff check --fix .` |
| `test` | `pytest -q` (engine, bridge, hub) |
| `hub` | the hub from this checkout (`make hub C:\Projects\MyShow`, `make hub PROJECT=...`) |
| `dcc-list` | the DCCs found here and whether Tik Manager is in them |
| `dcc-install` | this checkout's Tik Manager into every DCC found (`make dcc-install maya` on Windows for one) |
| `dcc-uninstall` | takes it out again |
| `docs-ref` | regenerates `docs/reference` from the code (a test fails when it is stale) |
| `version` | prints the version stamp |
| `installer` | the installer for this computer, or the platform named |
| `stage` | only the install folder, `build/stage-<platform>` |
| `server` | the relay and gateway package, `build/server` |
| `smoke` | smoke-tests `build/stage-<platform>` |
| `release` | `check`, `installer`, `server`, `smoke` |
| `clean` | deletes `build/` |

`dcc-install` from a checkout points the DCCs at the checkout, which is handy for
development; testers use the installer instead. Houdini and Nuke ship no PySide6, so their
hub needs another Python: the installer's own Python is found by itself, and from a
checkout `tik dcc install` records the `.venv` Python once the "Testing TM5 on other DCCs"
work (PR #14) is merged.

## In CI

`.github/workflows/package.yml` runs the same `packaging/build.py` steps on GitHub's
Windows, macOS and Linux runners, installs each package, smoke-tests it and attaches the
files to a draft release on a `v*` tag. It also signs and notarizes when the repository has
the signing secrets ([Installing](../installing.md), "For developers").
