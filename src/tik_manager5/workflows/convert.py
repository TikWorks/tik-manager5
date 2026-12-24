"""Turn a category's lists into a workflow file that publishes the same (decision 0019).

:func:`tik_manager5.workflows.bind.category_workflow` expands a category for one DCC, from
the plugins loaded there. This expands it for every DCC at once, from a description of the
plugins, so the graph editor can open on the publish a category has now. What a DCC does not
have is left out when the publish runs.

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

from tik_manager5.workflows.model import Step, Workflow, step_id_for

__all__ = ["workflow_from_category"]


def workflow_from_category(
    name: str,
    label: str,
    definition: Mapping[str, Any],
    plugins: Iterable[Mapping[str, Any]],
) -> Workflow:
    """The workflow ``name`` that publishes what a category's ``definition`` describes, as a
    plain chain: its scene validators, its extracts, the package validators it lists, then
    every other package validator on by default. A definition that lists neither
    ``validations`` nor ``extracts`` becomes every plugin on by default.

    ``plugins`` describes every DCC's plugins: ``kind`` (``validator`` or ``extractor``) and
    ``name``, and for a validator ``target`` (``scene`` or ``package``) and
    ``enabled_by_default``. A listed name it does not know is kept. Pre-publish hooks are not
    written: the engine adds them to every publish.
    """
    validators: dict[str, Mapping[str, Any]] = {}
    extractors: dict[str, Mapping[str, Any]] = {}
    for plugin in plugins:
        found = {"validator": validators, "extractor": extractors}.get(plugin["kind"])
        if found is not None:
            found.setdefault(str(plugin["name"]), plugin)

    def is_package(validator: str) -> bool:
        return validators.get(validator, {}).get("target", "scene") == "package"

    on_by_default = [n for n, p in validators.items() if p.get("enabled_by_default", True)]
    validations = definition.get("validations")
    extracts = definition.get("extracts")
    if validations is None and extracts is None:
        validations, extracts = on_by_default, extractors
    checks = [str(n) for n in validations or ()]
    package = [n for n in checks if is_package(n)]
    package += [n for n in on_by_default if is_package(n) and n not in package]
    chain = [("validator", n) for n in checks if not is_package(n)]
    chain += [("extractor", str(n)) for n in extracts or ()]
    chain += [("validator", n) for n in package]

    settings = definition.get("settings") or {}
    steps: list[Step] = []
    for kind, plugin_name in chain:
        steps.append(
            Step(
                id=step_id_for(plugin_name, [s.id for s in steps]),
                plugin=plugin_name,
                kind=kind,
                settings=copy.deepcopy(dict(settings.get(plugin_name) or {})),
            )
        )
    return Workflow(name=name, label=label, steps=tuple(steps))
