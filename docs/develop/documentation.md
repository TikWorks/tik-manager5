# This documentation

The pages are Markdown files in `docs/`, built with [Sphinx](https://www.sphinx-doc.org).
[Read the Docs](https://readthedocs.org) builds them on every push to `main`.

## Build it on your computer

```
make docs
```

Then open `build/docs/index.html`. A warning, such as a link that leads nowhere, stops the build, as it does on
Read the Docs.

## What is written by hand, and what is not

| Part | Comes from |
|---|---|
| The pages | You |
| [Python API](../reference/api) | The docstrings, on every build |
| Tables of settings, roles, categories, plugins, shortcuts | The code, on every build (`docs/_ext/tik_docs.py`) |
| [Command line](../reference/cli.md), [sidecar methods](../reference/sidecar-methods.md) | The code. Run `make docs-ref` after changing a command or a method, and commit the result. A test fails when they are out of date. |
| Diagrams | `tools/docs/diagrams.py`, which writes a light and a dark one |
| Pictures of the hub and Blender | Scripts in `tools/docs/`, see below |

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
```

Add names to retake only some, for example `shoot_hub.py /srv/northlight overview tree`. The hub's
pictures need PySide6 and Pillow. Blender's also need Linux with Xvfb. The other applications are
photographed by hand, with the same demo project.

## Style

- Start with what the reader wants to do. Put details further down, or on another page.
- Write short, whole sentences and everyday words.
- Use the words of the [glossary](../help/glossary.md), and only those.
- Name people John Smith and Jane Doe.
- Give every picture an `:alt:` text that says what it shows.
