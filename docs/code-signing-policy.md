# Code signing policy

Free code signing for the Windows installer is provided by
[SignPath.io](https://about.signpath.io), with a certificate from the
[SignPath Foundation](https://signpath.org).

## What is signed

Only the Windows installer (`TikManager5-<version>-win-x64-setup.exe`) built from this
repository's source by the **Release** workflow (`.github/workflows/release.yml`, run by
hand by a maintainer on `main`) on GitHub-hosted runners. Nothing built on a personal machine is
signed with this certificate. The Python and PySide6 the installer carries are their
maintainers' own builds, included unmodified.

The macOS app is signed and notarized with the project's own Apple Developer ID when one is
set up; the Linux packages are not signed and come with a `.sha256` file to check them
against.

## Team

- **Authors and reviewers:** [Arda Kutlu](https://github.com/masqu3rad3) (maintainer).
  Pull requests from anyone else are reviewed by a maintainer before they are merged.
- **Approvers:** [Arda Kutlu](https://github.com/masqu3rad3). Every signing request is
  approved by hand in SignPath.

Every team member uses multi-factor authentication on GitHub and SignPath.

## Privacy

Tik Manager 5 makes no network calls on its own. See [privacy](privacy.md) for what it
contacts and only when you set it up.
