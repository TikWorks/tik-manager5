# Releasing and signing

How a Tik Manager 5 release is built, signed and published, and the one-time setup each
signing service needs. Release builds come only from the **Package** workflow
(`.github/workflows/package.yml`) on GitHub-hosted runners, never from a personal machine.

## Cutting a release

1. Set `__version__` in `src/tik_manager5/__init__.py` (for example `5.0.0b1`) and merge it.
2. Tag that commit `v<version>` (for example `v5.0.0b1`) and push the tag. The workflow
   refuses a tag that does not match `__version__`.
3. The workflow builds and smoke-tests every package. For the Windows installer it sends a
   signing request to SignPath and waits (up to three hours) for a maintainer to approve it
   there.
4. It attaches everything to a **draft** release: the Windows installer, both macOS dmgs,
   the Linux `.deb` and tarball, the server packages, a `.sha256` per file and `SHA256SUMS`.
   Write the release notes and publish it.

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

1. **Make the repository public and publish one release** built by the workflow.
2. **Ask SignPath Foundation to add the project** to the existing organization (through the
   SignPath Foundation contact or support, naming the TM4 organization). What to tell them:
   - Project: Tik Manager 5, https://github.com/TikWorks/tik-manager5, the successor of
     Tik Manager 4 (same maintainer, already signed by SignPath Foundation).
   - License: LGPL-3.0-or-later for all of it; the bundled Python is PSF, PySide6/Qt
     LGPL-3.0, both unmodified upstream builds.
   - What is signed: the Inno Setup installer `TikManager5-<version>-win-x64-setup.exe`,
     built by GitHub Actions on GitHub-hosted runners (`.github/workflows/package.yml`).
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
