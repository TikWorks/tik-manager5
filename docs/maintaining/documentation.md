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
python tools/docs/shoot_blender.py /srv/northlight /opt/blender-4.2/blender
python tools/docs/shoot_krita.py /srv/northlight /opt/krita/AppRun
```

Add names to retake only some, for example `shoot_hub.py /srv/northlight overview tree`. The hub's
pictures need PySide6 and Pillow. Blender's and Krita's also need Linux with Xvfb, and each of them saves
new works, so give each a new demo project. The other applications are photographed by hand, with the same
demo project.

## Style

- Start with what the reader wants to do. Put details further down, or on another page.
- Write short, whole sentences and everyday words.
- Use the words of the [glossary](../source/user_guide/glossary.md), and only those.
- Name people John Smith and Jane Doe.
- Give every picture an `:alt:` text that says what it shows.
