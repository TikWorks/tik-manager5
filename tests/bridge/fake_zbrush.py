"""A stand-in for ZBrush's ``zbrush.commands``: buttons pressed with a file name set in
advance, the Tool palette, the ZPlugin menu and the prompts, enough for the ZBrush
handler, plugins and menu."""

from __future__ import annotations

import json
import os
import sys
import types


class ZBrush:
    def __init__(self):
        self.next_filename = None
        self.pressed = []
        self.tools = ["PolyMesh3D"]
        self.current = "PolyMesh3D"
        self.palettes = []
        self.buttons = []
        self.messages = []
        self.notes = []
        self.answers = []
        self.hotkeys = {}
        self.values = {"Transform:Edit": 1.0}

    # -- zbrush.commands ----------------------------------------------------------------

    def set_next_filename(self, path):
        self.next_filename = path

    def _write(self, path, kind):
        if not os.path.isdir(os.path.dirname(path) or "."):
            return  # ZBrush's dialog would say so; nothing is written
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"kind": kind, "tools": self.tools, "current": self.current}, handle)

    def press(self, button):
        path, self.next_filename = self.next_filename, None
        self.pressed.append((button, path))
        if button in ("File:Save As", "Tool:Save As", "Tool:Export"):
            self._write(path, button)
        elif button == "File:Open":
            with open(path, encoding="utf-8") as handle:
                self.tools = json.load(handle)["tools"]
        elif button in ("Tool:Load Tool", "Tool:Import"):
            if button == "Tool:Import" and self.current != "PolyMesh3D":
                raise AssertionError("an import over a tool replaces its mesh")
            name = os.path.splitext(os.path.basename(path))[0]
            self.tools.append(name)
            self.current = name
        elif button == "Transform:Edit":
            self.values[button] = 0.0 if self.values.get(button) else 1.0
        elif button.startswith("Tool:"):
            self.current = button.split(":", 1)[1]

    def get(self, path):
        return self.values.get(path, 0.0)

    def exists(self, path):
        # ZBrush says yes for "<palette>:<label>" when the label is the subpalette's name.
        if any(path == p + ":" + p.rsplit(":", 1)[1] for p in self.palettes):
            return True
        return path in self.palettes or path in [p for p, _cb in self.buttons]

    def add_subpalette(self, path, title_mode):
        self.palettes.append(path)

    def add_button(self, path, info, callback, initially_disabled=False, width=0.0, hotkey=""):
        self.buttons.append((path, callback))
        if hotkey:
            self.hotkeys[path] = hotkey

    def message_ok(self, text, title):
        self.messages.append(text)

    def show_note(self, text, item_path="", display_duration=0.0):
        assert display_duration > 0, "a note without a duration blocks ZBrush until clicked"
        self.notes.append(text)

    def ask_string(self, initial, title):
        return self.answers.pop(0) if self.answers else None


def install(monkeypatch):
    app = ZBrush()
    commands = types.ModuleType("zbrush.commands")
    for name in dir(app):
        if not name.startswith("_") and callable(getattr(app, name)):
            setattr(commands, name, getattr(app, name))
    package = types.ModuleType("zbrush")
    package.commands = commands
    monkeypatch.setitem(sys.modules, "zbrush", package)
    monkeypatch.setitem(sys.modules, "zbrush.commands", commands)
    return app
