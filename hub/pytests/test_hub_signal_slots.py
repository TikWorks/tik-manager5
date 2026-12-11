"""A button's clicked/triggered/toggled passes ``checked`` (a bool) to its slot. Connected
straight to a method whose first argument is something else (a login, a folder), that bool
lands there and the button silently does nothing (Add person, Import a TM4 commons)."""

from __future__ import annotations

import ast
from pathlib import Path

HUB = Path(__file__).resolve().parents[1] / "tik_manager5_hub"
SIGNALS = {"clicked", "triggered", "toggled"}
#: First arguments that are meant to take the checked bool, or treat False like "not given".
BOOL_OK = {"on", "checked", "_checked", "quiet", "thumbnails", "resolver", "name"}


def _offenders() -> list[str]:
    found = []
    for path in HUB.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            methods = {m.name: m for m in cls.body if isinstance(m, ast.FunctionDef)}
            for node in ast.walk(cls):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "connect"
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr in SIGNALS
                    and node.args
                ):
                    continue
                slot = node.args[0]
                if not (
                    isinstance(slot, ast.Attribute)
                    and isinstance(slot.value, ast.Name)
                    and slot.value.id == "self"
                    and slot.attr in methods
                ):
                    continue
                params = methods[slot.attr].args.args[1:]
                if params and params[0].arg not in BOOL_OK:
                    found.append(f"{path.name}:{node.lineno} {slot.attr}({params[0].arg})")
    return found


def test_no_button_passes_checked_into_a_real_argument():
    assert _offenders() == []
