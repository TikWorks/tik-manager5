"""Editing one launch profile's environment, extra paths and arguments (TM5-174).

The Launch Profiles settings page edits a profile's DCC and version in its row; Edit...
opens this dialog for the rest: one ``NAME=value`` per line for the environment, one
``NAME=folder`` per line for the extra paths (several lines may add to one variable, in
order) and the arguments as a command line.
"""

from __future__ import annotations

import shlex
import sys
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from tik_manager5_hub.theme import set_role

__all__ = [
    "LaunchProfileDialog",
    "args_text",
    "env_text",
    "parse_args",
    "parse_env",
    "parse_paths",
    "paths_text",
    "profile_summary",
]


def _pairs(text: str, what: str) -> list[tuple[str, str]]:
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if not sep or not name.strip():
            raise ValueError(f"{what} line {number}: write NAME=value")
        out.append((name.strip(), value.strip()))
    return out


def parse_env(text: str) -> dict[str, str]:
    """``{"A": "1"}`` from lines of ``A=1``."""
    return dict(_pairs(text, "Environment"))


def env_text(env: dict[str, str]) -> str:
    return "\n".join(f"{k}={v}" for k, v in (env or {}).items())


def parse_paths(text: str) -> dict[str, list[str]]:
    """``{"PYTHONPATH": ["/a", "/b"]}`` from ``PYTHONPATH=/a`` and ``PYTHONPATH=/b``."""
    out: dict[str, list[str]] = {}
    for name, folder in _pairs(text, "Extra paths"):
        if folder:
            out.setdefault(name, []).append(folder)
    return out


def paths_text(paths: dict[str, list[str]]) -> str:
    return "\n".join(f"{k}={f}" for k, folders in (paths or {}).items() for f in folders)


def parse_args(text: str) -> list[str]:
    """The arguments a profile's text names; quotes group words on every OS. On Windows a
    backslash separates folders and is never an escape, so a quoted Windows path stays whole
    and loses only its quotes (Windows' own non-POSIX split kept them in the argument). A
    ``#`` is an ordinary character, never a comment."""
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if sys.platform.startswith("win"):
        lexer.escape = ""
    try:
        return list(lexer)
    except ValueError as exc:
        raise ValueError(f"Arguments: {exc}") from None


def args_text(args: list[str]) -> str:
    """The text :func:`parse_args` reads back as ``args``."""
    if not sys.platform.startswith("win"):
        return " ".join(shlex.quote(a) for a in args or [])
    return " ".join(_win_quote(a) for a in args or [])


def _win_quote(arg: str) -> str:
    """``arg`` as one Windows word for :func:`parse_args`, where a backslash is no escape: a
    double quote inside closes the quoted part, adds a single-quoted ``"`` and reopens."""
    if arg and not any(c.isspace() or c in "\"'#" for c in arg):
        return arg
    return '"' + arg.replace('"', '"\'"\'"') + '"'


def profile_summary(value: dict[str, Any]) -> str:
    """What a row's Edit... button says: "2 variables, 1 path, 3 arguments"."""
    parts = []
    counts = (
        (len(value.get("env") or {}), "variable"),
        (sum(len(v) for v in (value.get("paths") or {}).values()), "path"),
        (len(value.get("args") or []), "argument"),
    )
    for count, word in counts:
        if count:
            parts.append(f"{count} {word}{'' if count == 1 else 's'}")
    return ", ".join(parts) or "Environment..."


class LaunchProfileDialog(QDialog):
    def __init__(self, name: str, value: dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Launch profile {name}")
        self.setMinimumWidth(640)
        self._value = dict(value)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        hint = QLabel(
            "The DCC starts with this environment. $NAME and ${NAME} read another "
            "variable: the project is TIK_PROJECT_ROOT, the task TIK_TASK_ID. Extra paths "
            "go ahead of what the variable already holds."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        layout.addWidget(hint)
        form = QFormLayout()
        self.label = QLineEdit(str(value.get("label") or ""))
        self.label.setPlaceholderText(f"Shown in the Launch menu (else {name})")
        self.env = QPlainTextEdit(env_text(value.get("env") or {}))
        self.env.setPlaceholderText("MAYA_DISABLE_CIP=1\nSTUDIO_TOOLS=${TIK_PROJECT_ROOT}/tools")
        self.paths = QPlainTextEdit(paths_text(value.get("paths") or {}))
        self.paths.setPlaceholderText("PYTHONPATH=//server/pipeline/python\nMAYA_MODULE_PATH=...")
        self.args = QLineEdit(args_text(value.get("args") or []))
        self.args.setPlaceholderText("-noAutoloadPlugins")
        for editor in (self.env, self.paths):
            editor.setMinimumHeight(96)
        form.addRow("Label", self.label)
        form.addRow("Environment", self.env)
        form.addRow("Extra paths", self.paths)
        form.addRow("Arguments", self.args)
        layout.addLayout(form)
        self.problem = QLabel("")
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self) -> dict[str, Any]:
        """The profile with this dialog's fields; raises ``ValueError`` on a bad line."""
        out = {k: v for k, v in self._value.items() if k not in ("label", "env", "paths", "args")}
        label = self.label.text().strip()
        env = parse_env(self.env.toPlainText())
        paths = parse_paths(self.paths.toPlainText())
        args = parse_args(self.args.text())
        for key, found in (("label", label), ("env", env), ("paths", paths), ("args", args)):
            if found:
                out[key] = found
        return out

    def accept(self) -> None:
        try:
            self.value()
        except ValueError as exc:
            self.problem.setText(str(exc))
            self.problem.show()
            return
        super().accept()
