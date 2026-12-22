# Python API

Every module, class and function, written from the source code each time this site is built.
It always matches the version you are reading about.

New to it? Start with [automation](../develop/automation.md), which has short examples, or
[your first plugin](../develop/first-plugin.md).

| Package | What it is | Import it from |
|---|---|---|
| [`tik_manager5`](../api/tik_manager5/index) | The engine: projects, works, publishes, settings, plugins | Anywhere with Python 3.9 or newer |
| [`tik_bridge`](../api/tik_bridge/index) | What runs inside Maya, Houdini, Nuke and the others | Inside a DCC |
| [`tik_relay`](../api/tik_relay/index) | The service that hands out version numbers from one place | The relay machine |
| [`tik_gateway`](../api/tik_gateway/index) | The server that signs external people in | The gateway machine |

```{toctree}
:hidden:
:maxdepth: 1

../api/tik_manager5/index
../api/tik_bridge/index
../api/tik_relay/index
../api/tik_gateway/index
```
