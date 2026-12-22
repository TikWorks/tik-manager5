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
- Use the [words](../help/glossary.md) of this documentation, in the code too.
- A new store must pass `tests/store_contract.py`.

## Sending a change

Branch from `main` and open a pull request to `main`. Keep it to one change, and say how you tested it and in
which DCC. For anything bigger than a small fix, open an
[issue](https://github.com/TikWorks/tik-manager5/issues) first.

Tik Manager 5 is LGPL-3.0-or-later, and your change is released under the same licence.
