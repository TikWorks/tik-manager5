# Releasing and signing

How Tik Manager 5 is branched, tested, built, signed and published, and the one-time setup
each signing service needs. Release builds come only from GitHub Actions on GitHub-hosted
runners, never from a personal machine.

## Branches

Trunk-based, with `main` as the only long-lived branch. There is no `dev` branch.

- Every change is a short-lived branch and a pull request into `main`.
- **CI** (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`:
  ruff and pytest on Windows and Linux for Python 3.9, 3.10, 3.11 and 3.13 and on macOS
  for 3.9 and 3.13 (macOS runners are scarce), the Python 3.9 compile of the engine and
  the DCC bridge, and the hub tests on all three.
- **Package** (`.github/workflows/package.yml`) runs on every pull request too: it builds the
  Windows installer, both macOS dmgs and the Linux `.deb` and tarball, installs each one on
  a clean runner and smoke-tests it, unsigned. Its artifacts are handy test builds.
- Merge only when both are green. `main` must always be releasable.
- A release is a commit on `main`, chosen by running the Release workflow on it. A fix for an
  old release goes to `main` and ships in the next one.

## Cutting a release

Releases are manual, as Tik Manager 4's are: nothing is released by a merge, a push or a tag.

1. Open a pull request titled "Release 5.0.0b1" that only sets `__version__` in
   `src/tik_manager5/__init__.py` (label it `skip-changelog`) and merge it. PEP 440 pre-release versions (`a`, `b`, `rc`, `.dev`) become
   GitHub pre-releases.
2. On GitHub: **Actions > Release > Run workflow**, branch `main`, mode **draft release**.
   The workflow refuses to run when the tag `v<version>` or a release of that name already
   exists, or when it is not on `main`.
3. It builds and smoke-tests every package (the Package workflow, called with
   `release: true`). When `SIGNPATH_API_TOKEN` is set, the Windows installer goes to SignPath
   and the run waits (up to three hours) for a maintainer to approve it there.
4. It makes a **draft** release `v<version>` on that commit with everything attached: the
   Windows installer, both macOS dmgs, the Linux `.deb` and tarball, the server packages, a
   `.sha256` per file and `SHA256SUMS`, and GitHub's generated list of merged pull requests.
   Edit the notes and press **Publish release**; publishing creates the tag `v<version>`.
5. Bump `__version__` on `main` to the next version in a pull request.

### Versions and release notes

Feature and fix pull requests never edit `__version__` and there is no hand-kept notes
file, so they never conflict with each other. Label each pull request instead: `enhancement`,
`bug`, `dcc`, `packaging` or `documentation` (`skip-changelog` leaves it out). The draft
release lists every pull request merged since the last release, grouped by those labels
(`.github/release.yml`); tidy that text before publishing. The only change that touches the
version is the small release pull request of step 1.

Mode **build only** runs step 3 without signing and makes no release: the packages are the
run's `release-files` artifact. It works on any branch.

| Platform | File | Signed by |
|---|---|---|
| Windows | `TikManager5-<version>-win-x64-setup.exe` | SignPath, SignPath Foundation certificate |
| macOS | `TikManager5-<version>-osx-arm64.dmg`, `-osx-x64.dmg` | Our Apple Developer ID, notarized (when set up) |
| Linux | `tik-manager5_<version>_amd64.deb`, `tik-manager5-<version>-linux-x64.tar.gz` | Not signed; `.sha256` |

## Windows: SignPath Foundation (free for open source)

Tik Manager 4 is already signed through SignPath Foundation (`deploy.yml` in
masqu3rad3/tik_manager4), and Tik Manager 5 uses the same SignPath organization, signing
policy name and the same kind of artifact configuration. It needs a project of its own
there, and SignPath Foundation checks each project against its conditions
(https://signpath.org/terms): an OSI license for every component and no proprietary part
(decision 0016), a **public** repository, actively maintained, **already released** in the
form to be signed, functionality described on the download page, multi-factor
authentication for every team member, a "Code signing policy" on the home page
([ours](../code-signing-policy.md), linked from the README) and a manual approval of every
signing request. So the Tik Manager 5 project can only be added once the repository is
public and has one (unsigned) release.

1. **Publish one release** built by the Release workflow (the repository is public since
   2026-12-14).
2. **Ask SignPath Foundation to add the project** to the existing organization (through the
   SignPath Foundation contact or support, naming the TM4 organization). What to tell them:
   - Project: Tik Manager 5, https://github.com/TikWorks/tik-manager5, the successor of
     Tik Manager 4 (same maintainer, already signed by SignPath Foundation).
   - License: LGPL-3.0-or-later for all of it; the bundled Python is PSF, PySide6/Qt
     LGPL-3.0, both unmodified upstream builds.
   - What is signed: the Inno Setup installer `TikManager5-<version>-win-x64-setup.exe`,
     built by GitHub Actions on GitHub-hosted runners (`.github/workflows/release.yml`, which
     runs `.github/workflows/package.yml`).
   - Team: Arda Kutlu (author, reviewer, approver). MFA on GitHub and SignPath.
   - Code signing policy: https://github.com/TikWorks/tik-manager5/blob/main/docs/code-signing-policy.md
   - Privacy: https://github.com/TikWorks/tik-manager5/blob/main/docs/privacy.md (no
     telemetry; network only to servers the user sets up).
3. **In SignPath**, once the project exists: slug `tik_manager5`, linked to the GitHub.com
   trusted build system with the repository `TikWorks/tik-manager5`; signing policy
   `release-signing` (manual approval, as TM4's); artifact configuration `zip-pe-signing`
   with the content of `packaging/windows/signpath-artifact-configuration.xml`. Let the CI
   user whose API token TM4 uses submit to it (or make a new token).
4. **In GitHub**: TikWorks/tik-manager5 > Settings > Secrets and variables > Actions, add the
   secret `SIGNPATH_API_TOKEN` (TM4's secret lives in the masqu3rad3/tik_manager4 repository
   and is not visible to the TikWorks organization). The organization id is in the workflow,
   as in TM4's.

Until then the Windows installer is unsigned: SmartScreen shows "Windows protected your
PC" (More info > Run anyway). Closed beta builds stay unsigned. The uninstaller inside the
installer stays unsigned either way.

## macOS: Apple Developer ID (paid)

SignPath does not sign macOS apps. Signing and notarization need an Apple Developer Program
membership (99 USD a year) in the maintainer's or an organization's name:

1. Create a **Developer ID Application** certificate (Xcode > Settings > Accounts, or
   developer.apple.com > Certificates), export it with its key as a `.p12`.
2. Create an app-specific password at https://account.apple.com (Sign-In and Security).
3. Add the secrets: `MACOS_CERT_P12` (the .p12, base64), `MACOS_CERT_PASSWORD`,
   `MACOS_SIGN_IDENTITY` (`Developer ID Application: Name (TEAMID)`), `APPLE_ID`,
   `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD`.

Without them the dmgs are ad-hoc signed: the first start needs right-click > Open.

## Linux

Nothing to set up. The `.deb` installs into `/opt/tik-manager5` on Debian, Ubuntu and their
relatives; the tarball's `install.sh` installs for one user on any distribution. An
AppImage is not offered: the DCC integrations point at a fixed install folder, and an
AppImage moves on every start.
