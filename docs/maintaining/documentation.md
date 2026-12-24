# This documentation

The pages are Markdown files in `docs/source/`, built with [Sphinx](https://www.sphinx-doc.org) and its
[MyST](https://myst-parser.readthedocs.io) add-on, which reads Markdown. `.rst` pages work too.
[Read the Docs](https://readthedocs.org) builds them on every push to `main`.

## Build it on your computer

```
make docs
```

Then open `build/docs/index.html`. A warning, such as a link that leads nowhere, stops the build, as it does on
Read the Docs.

## Where things are

| | |
|---|---|
| `.readthedocs.yaml` | What Read the Docs reads first. It has to stay at the top of the repository. |
| `docs/requirements.txt` | The pinned packages, for Read the Docs, for CI and for `make docs` |
| `docs/source/conf.py` | The Sphinx settings |
| `docs/source/*.md` | The seven entries of the side menu. The folder beside one, such as `user_guide/`, has the pages under it. |
| `docs/maintaining`, `docs/decisions`, `docs/design`, `docs/examples` | Notes and examples that are not pages of the site |

To add a page, put it in one of those folders and name it in the `toctree` of the page above it.

## What is written by hand, and what is not

| Part | Comes from |
|---|---|
| The pages | You |
| [Python API](../source/developers_guide/api) | The docstrings, on every build |
| Tables of settings, roles, categories, plugins, shortcuts | The code, on every build (`docs/source/_ext/tik_docs.py`) |
| [Command line](../source/developers_guide/cli.md), [sidecar methods](../source/developers_guide/sidecar_methods.md) | The code. Run `make docs-ref` after changing a command or a method, and commit the result. A test fails when they are out of date. |
| Diagrams | `tools/docs/diagrams.py`, which writes a light and a dark one |
| Pictures of the hub, Blender and Krita | Scripts in `tools/docs/`, see below |

To put one of those tables on a page:

````
```{tik-settings} publish
```
````

## Pictures

Every picture shows the same made-up show, *The Lighthouse*, so that they fit together and never show a
real project. When the hub changes, take them again:

```
python tools/docs/demo_project.py /srv/northlight
python tools/docs/shoot_hub.py /srv/northlight
python tools/docs/shoot_advanced.py /srv/northlight
python tools/docs/shoot_blender.py /srv/northlight /opt/blender-4.2/blender
python tools/docs/shoot_krita.py /srv/northlight /opt/krita/AppRun
```

Add names to retake only some, for example `shoot_hub.py /srv/northlight overview tree`. The hub's
pictures need PySide6 and Pillow, and ffmpeg for the review window's (without it the demo's previews are single
pictures and `review-window` stops). Blender's and Krita's also need Linux with Xvfb, and each of them saves
new works, so give each a new demo project. The other applications are photographed by hand, with the same
demo project.

## After a pull request is merged

Every branch is responsible for its documentation. Once a pull request is merged, the person or agent who made it
does this before the work counts as finished:

1. Start a small branch from the new `main`, for the documentation only.
2. Read the merged diff as somebody who uses Tik Manager, and look for:
   - something new to click, set or type: the page about that task in `user_guide/` or `studio_guide/`;
   - something that behaves differently: search `docs/source/` for its name, and correct every page that says otherwise;
   - a question or a problem people will now have: `faq.md`;
   - a record, a setting, a command or a method: `developers_guide/`;
   - a choice between two ways: the decision in `docs/decisions/`;
   - a window that looks different: its pictures, see [Pictures](#pictures).
3. If something costs space or time, say how much, with numbers that were measured and how.
4. Run `make docs` and `pytest tests/test_docs.py`.
5. Open a pull request with the label `documentation`, and name the one it follows.

If nothing has to change, say so on the work's thread or ticket and stop there. A pull request that only changes
documentation needs no follow-up.

Two things cannot wait for the follow-up, because the checks fail without them: the pages written by `make docs-ref`,
and links or pictures that the change itself breaks. Documentation that is already written may go in with the change
too. The follow-up is then only a last look.

## Style

- Start with what the reader wants to do. Put details further down, or on another page.
- Write short, whole sentences and everyday words.
- Use the words of the [glossary](../source/user_guide/glossary.md), and only those.
- Name people John Smith and Jane Doe.
- Give every picture an `:alt:` text that says what it shows.
