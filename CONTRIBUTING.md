# Contributing

Thank you for helping. Tik Manager 5 is LGPL-3.0-or-later; by sending a pull request you
agree that your change is released under the same license.

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. `make dev` sets up a virtual environment with everything needed (`make help` lists the rest).
3. Follow `CLAUDE.md` (the repository's working rules): Python 3.9-compatible engine and
   bridge, standard library only in the engine, write-once records, Tik Manager 4's terms.
4. Before you push, run:

   ```
   ruff check .
   ruff format --check .
   pytest -q
   ```

5. Keep a pull request to one change and say how you tested it (and in which DCC, if any).
6. Branch from `main` and target `main`: it is the only long-lived branch (trunk-based, no
   `dev`). CI and the installer builds run on every pull request and must be green before
   it merges. Releases are cut by hand from `main` ([releasing](docs/maintaining/releasing.md)).
7. After it merges, check the documentation against it and send what is missing as a small
   follow-up ([how](docs/maintaining/documentation.md#after-a-pull-request-is-merged)).

Use universal placeholder names in examples and tests (John Smith, Jane Doe).
