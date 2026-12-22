# Contributing

## A working checkout

You need Python 3.11 or newer.

```
git clone https://github.com/TikWorks/tik-manager5
cd tik-manager5
make dev
```

On Windows this runs `make.bat`; type `.\make` in PowerShell. `make dev` creates `.venv` with everything in it, and
then installs this checkout into the DCCs it finds. Add `--no-dcc` to leave them alone.

| | |
|---|---|
| `make hub` | Start the hub from this checkout |
| `make check` | Everything a commit must pass: ruff and every test |
| `make tests --unit` | Only the unit tests (`--integration`, `--hub`). With GNU make: `make tests-unit` |
| `make docs` | Build this documentation |
| `make installer` | Build the installer for this computer |
| `make help` | The rest |

## The rules

- The engine and the bridge run inside DCCs, down to Maya 2023. They must work on **Python 3.9**, and
  the engine uses the standard library only.
- Records are **write-once**. Never add an update to the store.
- Never order anything by time across computers.
- Use the [words](../user_guide/glossary.md) of this documentation, in the code too.
- A new store must pass `tests/store_contract.py`.

## Sending a change

Branch from `main` and open a pull request to `main`. Keep it to one change, and say how you tested it and in
which DCC. For anything bigger than a small fix, open an
[issue](https://github.com/TikWorks/tik-manager5/issues) first.

Once it is merged, read the pages about what you changed, and send a small second pull request if they no longer tell
the whole story.

Tik Manager 5 is LGPL-3.0-or-later, and your change is released under the same licence.

## Notes for maintainers

These are kept in the repository and are not part of this site:

- [Writing and building this documentation](https://github.com/TikWorks/tik-manager5/tree/main/docs/maintaining/documentation.md)
- [Packaging](https://github.com/TikWorks/tik-manager5/tree/main/docs/maintaining/packaging.md) and [releasing](https://github.com/TikWorks/tik-manager5/tree/main/docs/maintaining/releasing.md)
- [Testing on Windows](https://github.com/TikWorks/tik-manager5/tree/main/docs/maintaining/testing-on-windows.md), step by step
- [Decisions](https://github.com/TikWorks/tik-manager5/tree/main/docs/decisions) and [designs](https://github.com/TikWorks/tik-manager5/tree/main/docs/design): why Tik Manager works the way it does
