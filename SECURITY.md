# Security policy

Please report a security problem privately, not in a public issue: use **Report a
vulnerability** on the repository's Security tab (GitHub private vulnerability reporting).
Say what you found, how to reproduce it and which version you used. You will get an answer
within a week.

Security fixes go into the newest release. The security model (people, roles, studio
plugins, the gateway) is described in `docs/` (start at `docs/source/index.md`).

Release installers are built only by GitHub Actions from this repository. The Windows
installer is signed (see [the code signing policy](docs/code-signing-policy.md)); every
installer has a `.sha256` beside it on the release page.
