# Building the packages

`make.bat` (Windows) and `Makefile` (macOS, Linux) at the top of the repository run the
same jobs, all in `packaging/make.py`. On Windows type `make <job> [platform]` in a Command
Prompt at the checkout (`.\make` in PowerShell, or `make.bat` wherever `make` is not found); elsewhere `make <job> [TARGET=platform]`.
`make help` lists them.

## Once per computer

You need Python 3.11 or newer (from python.org on Windows; the `py` launcher is found) and,
for the Windows installer, Inno Setup 6 (6.2 or newer):

```
winget install JRSoftware.InnoSetup
make dev
```

`make dev` makes `.venv` in the checkout with the engine, ruff, pytest, PySide6 and
pytest-qt; run again, it reuses `.venv` and installs only what is missing or out of date.
Then it installs this checkout's Tik Manager into every DCC found, as `make dcc-install`
does: `make dev maya houdini` takes only those, `make dev --no-dcc` leaves the DCCs alone
(with the Makefile, `make dev DCC=maya,houdini` and `make dev DCC=none`). A DCC that fails
is reported and the `.venv` is ready all the same.
Every later job uses that `.venv` on its own, so there is nothing to activate. To use it by
hand, `make shell` opens a new shell with it active (`exit` leaves it), or activate it
yourself: `.venv\Scripts\activate.bat` (cmd), `.venv\Scripts\Activate.ps1` (PowerShell),
`source .venv/bin/activate` (bash, zsh). `make dev` cannot activate it in the shell you typed
it in: a command only changes its own environment, never the shell that started it.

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
| Linux | `build/installers/tik-manager5_<version>_amd64.deb` and `tik-manager5-<version>-linux-x64.tar.gz`, each with its `.sha256` |

The first run downloads the pinned Python (python-build-standalone) and PySide6 into
`build/` and checks their SHA-256 against `packaging/python-pins.json`; later runs reuse
them. The engine wheel and the install folder are rebuilt every time. A Windows installer
is built on Windows and a `.dmg` on a Mac; the Linux .deb and tarball build anywhere.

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
[Install](../source/installation.md) tells testers what to click). On a Mac,
`MACOS_SIGN_IDENTITY="Developer ID Application: ..."` signs with your certificate instead of
ad hoc; notarizing stays in the CI workflow. Code signing is tracked as TM5-53.

## Every job

| Job | What it does |
|---|---|
| `dev` | `.venv` with the engine (editable), dev tools, PySide6 and pytest-qt, then the DCCs (`make dev maya`, `make dev --no-dcc`) |
| `shell` | a new shell with `.venv` active |
| `check` | `lint` then `tests` |
| `lint` | `ruff check .` and `ruff format --check .` |
| `format` | `ruff format .` and `ruff check --fix .` |
| `tests` | every test; `make tests --unit`, `--integration` or `--hub` (any mix) runs only those suites, and other arguments go to pytest (`make tests --unit -k publish`). The Makefile spells them `make tests-unit`, `make tests-integration`, `make tests-hub` (GNU make takes `--unit` as its own option), with pytest arguments in `ARGS=`; make.bat accepts both spellings |
| `hub` | the hub from this checkout (`make hub C:\Projects\MyShow`, `make hub PROJECT=...`) |
| `dcc-list` | the DCCs found here and whether Tik Manager is in them |
| `dcc-install` | this checkout's Tik Manager into every DCC found (`make dcc-install maya` on Windows for one) |
| `dcc-uninstall` | takes it out again |
| `docs-ref` | regenerates the command line and sidecar pages from the code (a test fails when it is stale) |
| `docs` | builds the documentation site into `build/docs/index.html`, as Read the Docs does ([how it works](documentation.md)) |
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
checkout `tik dcc install` records the `.venv` Python.

## In CI

`.github/workflows/package.yml` runs the same `packaging/build.py` steps on GitHub's
Windows, macOS and Linux runners on every pull request, installs each package and
smoke-tests it. The manual Release workflow (`.github/workflows/release.yml`) runs it again,
signs and notarizes when the repository has the signing secrets, and attaches the files to a
draft release ([Releasing](releasing.md)).

### Signing in CI

Signing runs only when the repository has the secrets.

- **Windows** releases are signed through SignPath with the SignPath Foundation certificate, when the
  secret `SIGNPATH_API_TOKEN` exists. The workflow waits until a maintainer approves the request in SignPath
  (`packaging/windows/signpath-artifact-configuration.xml` says what gets signed). A certificate of
  our own works too: `WINDOWS_CERT_PFX` and `WINDOWS_CERT_PASSWORD`.
- **macOS** needs `MACOS_CERT_P12`, `MACOS_CERT_PASSWORD` and `MACOS_SIGN_IDENTITY` (Developer ID), and
  `APPLE_ID`, `APPLE_TEAM_ID` and `APPLE_APP_PASSWORD` for notarization.

Without them the builds are unsigned, and the workflow's summary says so.
