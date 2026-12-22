# Write your first check

We will write a check that stops a publish when a Maya scene has a mesh still called `pCube1`. It takes one
file.

## 1. Let Tik Manager write the start

```
tik plugins new validator default_names --dcc maya --scope user
```

It prints the file it made. The file already works, and has a comment on every line you may want to change.

## 2. Say what is wrong

Replace its content with this:

```python
"""No mesh keeps the name Maya gave it."""

import re

from tik_manager5.plugins import ValidationResult, Validator

DEFAULT = re.compile(r"^p(Cube|Sphere|Cylinder|Plane|Cone|Torus)\d+$")


class DefaultNames(Validator):
    name = "default_names"
    label = "Default Names"
    dcc = "maya"
    version = "1"

    def check(self, context):
        from maya import cmds

        found = [n for n in cmds.ls(type="transform") if DEFAULT.match(n)]
        if found:
            return ValidationResult.failed(
                "%d objects still have a default name." % len(found), items=found
            )
        return ValidationResult.ok("Every object has a name.")

    def select(self, context, result):
        from maya import cmds

        cmds.select(result.items)
```

- `check` returns one of `ok`, `warning` or `failed`. The sentence is what the artist reads.
- `items` is what is wrong. Because there is a `select`, the Publish window lights up its **Select** button.
- `maya` is imported inside the methods, so that the hub can read the file outside Maya.

## 3. Try it without opening Maya

```
tik plugins test default_names bolt_v003.mb
```

This opens the scene in `mayapy`, runs your check and prints the result.

## 4. See it in the hub

**Project > Plugins...** lists every plugin, where it came from, and what went wrong if one did not
load.

```{image} /images/hub/plugins.webp
:alt: The Plugins window
```

## 5. Give it to everyone

1. Move the file to `<studio folder>/plugins/maya/`.
2. Approve it in **Settings > Studio > Plugin approval**, or with `tik studio approve-plugins`.
3. Add it to the [categories](../studio_guide/categories.md) that should run it.

## Where next

Give it a **Fix** button, a setting, or let artists ignore it with a reason: see
[Writing plugins](plugins.md#a-validator).
