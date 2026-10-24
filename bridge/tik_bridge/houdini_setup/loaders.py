"""Tik Import loader nodes for Houdini: TM4's ``tik_sop_import`` and ``tik_lop_import``
HDAs, reading TM5 records.

A loader node picks one publish and follows it: its LIVE version, its PROMOTED version,
or a pinned number. It reads the chosen element (Alembic, USD or a geometry file in a
SOP network; any USD in a LOP network) and carries the input stamp, so saves record it
as an input and the hub's scene inventory lists it.

Better than TM4:

* the node stores the publish's id and how it follows (``live``, ``promoted`` or a
  pinned number), never menu indexes or names, so it survives renames, new tasks and
  reordered menus;
* nothing global changes: TM4 set the current project for every cook; here the
  project's records are read through one engine per project, kept for the session, and
  a resolve is a lookup in its index, not an initialisation per node;
* LIVE and PROMOTED loaders re-resolve when the scene opens (:func:`refresh_scene`);
  a pinned one never moves;
* the definitions are built from this file into ``$HOUDINI_USER_PREF_DIR/otls`` on first
  start (:func:`ensure_assets`), so there is no binary to install by hand and the node
  and the code it calls never drift apart.

Python 3.9 syntax. ``hou`` is imported when a function runs.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

__all__ = [
    "ASSET_FILE",
    "ASSET_VERSION",
    "FOLLOW",
    "LOP_TYPE",
    "SOP_TYPE",
    "build_assets",
    "element_menu",
    "ensure_assets",
    "is_loader",
    "on_parm_changed",
    "pick",
    "publish_choices",
    "refresh_scene",
    "retarget",
    "update",
]

ASSET_VERSION = "1.0"
SOP_TYPE = "tik_manager5::tik_sop_import::" + ASSET_VERSION
LOP_TYPE = "tik_manager5::tik_lop_import::" + ASSET_VERSION
ASSET_FILE = "tik_manager5_loaders.hda"
#: How a loader picks its version (the ``tik_follow`` menu), with labels.
FOLLOW = (("live", "LIVE"), ("promoted", "PROMOTED"), ("pinned", "Pinned version"))
#: Seconds a loader's element menu that still cannot resolve waits before reading the
#: share again: another machine's promote or new version shows in the menu within this.
MENU_RETRY_SECONDS = 5.0
#: node path -> (the parameters it failed with, when it last refreshed for the menu).
_MENU_MISSES: Dict[str, Tuple[Tuple[str, str, int, str], float]] = {}

ALEMBIC = (".abc",)
USD = (".usd", ".usda", ".usdc", ".usdz", ".usdnc", ".usdlc")
GEOMETRY = (".bgeo", ".bgeo.sc", ".bgeo.gz", ".geo", ".obj", ".stl", ".ply", ".vdb")
#: SOP loader: extension group -> (the asset's file parameter, switch input). Nodes inside
#: a locked asset cannot be edited, so the readers inside read these parameters through
#: channel references; ``update`` only ever sets the asset's own parameters.
SOP_READERS = (
    (ALEMBIC, "tik_abc_file", 0),
    (USD, "tik_usd_file", 1),
    (GEOMETRY, "tik_geo_file", 2),
)
#: File parameter -> (inner node, its type, its file parameter) in the SOP asset.
SOP_INNER = {
    "tik_abc_file": ("ALEMBIC", "alembic", "fileName"),
    "tik_usd_file": ("USD", "usdimport", "filepath1"),
    "tik_geo_file": ("FILE", "file", "file"),
}
#: LOP loader: its file parameter, read by the reference node inside.
LOP_READER = ("tik_usd_file", "REFERENCE", "filepath1")

_CALL = "__import__('tik_bridge.houdini_setup.loaders', fromlist=['loaders'])."
_ENGINES: Dict[str, Any] = {}


def _hou():
    import hou

    return hou


def is_loader(node) -> bool:
    try:
        name = node.type().name()
    except AttributeError:
        return False
    return name.split("::")[:2] in (SOP_TYPE.split("::")[:2], LOP_TYPE.split("::")[:2])


def _is_lop(node) -> bool:
    return "tik_lop_import" in node.type().name()


def _value(node, name: str, default: Any = "") -> Any:
    parm = node.parm(name)
    return parm.eval() if parm is not None else default


def _raw(parm) -> Optional[str]:
    """A string parameter's unexpanded value (``$JOB/...``), else None."""
    try:
        return parm.unexpandedString()
    except Exception:  # not a string parameter (hou.OperationFailed)
        return None


def _set(node, name: str, value: Any) -> None:
    """Set a parameter only when it changes (no needless dirty scene), locked ones too."""
    parm = node.parm(name)
    if parm is None or parm.eval() == value or _raw(parm) == value:
        return
    locked = getattr(parm, "locked", False) or (hasattr(parm, "isLocked") and parm.isLocked())
    if locked:
        parm.lock(False)
    parm.set(value)
    if locked:
        parm.lock(True)


# -- the project -------------------------------------------------------------------------


def project_root(node) -> str:
    """The node's project: its ``tik_project``, else ``$JOB``, else ``TIK_PROJECT_ROOT``."""
    root = str(_value(node, "tik_project") or "").strip()
    if not root:
        root = _hou().getenv("JOB") or os.environ.get("TIK_PROJECT_ROOT") or ""
    return root


def engine_for(root: str):
    """One read engine per project for the whole Houdini session."""
    if not root:
        raise LookupError("Set the project (or $JOB) on this node first.")
    key = os.path.normcase(os.path.abspath(root))
    if key not in _ENGINES:
        from tik_bridge.session import open_engine

        _ENGINES[key] = open_engine(root)
    return _ENGINES[key]


# -- resolving -----------------------------------------------------------------------------


def _split_ext(path: str) -> str:
    lower = str(path).lower()
    for ext in (".bgeo.sc", ".bgeo.gz"):
        if lower.endswith(ext):
            return ext
    return os.path.splitext(lower)[1]


def _elements(record) -> List[Mapping[str, Any]]:
    return [e for e in record.body.get("elements") or [] if isinstance(e, Mapping)]


def _entry(record, role: str) -> Mapping[str, Any]:
    elements = _elements(record)
    if role:
        picked = [e for e in elements if e.get("role") == role]
    else:
        entry = record.body.get("entry")
        picked = [e for e in elements if entry in (e.get("role"), e.get("path"))]
        picked = picked or elements[:1]
    if not picked:
        raise LookupError(
            "v%03d has no %s element." % (int(record.body.get("number", 0)), role or "")
        )
    return picked[0]


def resolve(node, refresh: bool = True) -> Tuple[Any, Mapping[str, Any], str]:
    """``(publish version, element, absolute path)`` the node reads now. ``refresh=False``
    resolves from the engine's index as it is (the caller just refreshed it)."""
    publish_id = str(_value(node, "tik_publish_id") or "")
    if not publish_id:
        raise LookupError("Pick a publish.")
    engine = engine_for(project_root(node))
    follow = str(_value(node, "tik_follow") or "live")
    pinned = int(_value(node, "tik_number") or 0) if follow == "pinned" else None
    via = "promoted" if follow == "promoted" else "live"
    try:
        record = engine.resolve(publish_id, pinned, via=via, refresh=refresh)
    except Exception as exc:  # unknown id, missing number, no access
        raise LookupError(str(exc) or type(exc).__name__) from exc
    if record is None:
        raise LookupError(
            "Nothing is promoted yet." if via == "promoted" else "The publish has no versions."
        )
    entry = _entry(record, str(_value(node, "tik_element") or ""))
    # This machine's fresh local copy when it holds one (decision 0014), else the share.
    abs_path = os.path.abspath(str(engine.ctx.file_path(record, str(entry.get("path") or ""))))
    sequence = entry.get("sequence")
    if isinstance(sequence, Mapping) and sequence.get("first_file"):
        abs_path = os.path.join(abs_path, *str(sequence["first_file"]).split("/"))
    return record, entry, abs_path


def _reader(node, abs_path: str) -> Tuple[str, Optional[int]]:
    """``(the asset's file parameter, switch input or None)`` that reads ``abs_path``."""
    ext = _split_ext(abs_path)
    if _is_lop(node):
        if ext not in USD:
            raise LookupError("A LOP loader reads USD; this element is %s." % (ext or "a folder"))
        return LOP_READER[0], None
    for extensions, parm, index in SOP_READERS:
        if ext in extensions:
            return parm, index
    raise LookupError("A SOP loader cannot read %s files." % (ext or "these"))


def update(node, refresh: bool = True) -> str:
    """Resolve the node, point its reader at the file and stamp it. Returns "" or what
    is wrong (also shown on the node, in ``tik_resolved``). ``refresh`` as in ``resolve``."""
    from tik_bridge.handlers.houdini import HoudiniHandler, job_relative

    try:
        record, entry, abs_path = resolve(node, refresh=refresh)
        parm, index = _reader(node, abs_path)
    except Exception as exc:  # shown on the node; a cook never breaks on it
        message = str(exc) or type(exc).__name__
        _set(node, "tik_resolved", "(!) " + message)
        return message
    for _extensions, other, _index in () if _is_lop(node) else SOP_READERS:
        if other != parm:
            _set(node, other, "")
    _set(node, parm, job_relative(abs_path))
    if index is not None:
        _set(node, "tik_reader", index)
    number = int(record.body.get("number", 0))
    _set(node, "tik_resolved", "v%03d  %s" % (number, abs_path.replace("\\", "/")))
    handler = HoudiniHandler()
    handler.write_input_stamp(node, record.id, number)
    handler.write_ingest_info(
        node,
        {
            "role": str(entry.get("role") or ""),
            "mode": "reference",
            "ingestor": "tik_lop_import" if _is_lop(node) else "tik_sop_import",
            "follows": str(_value(node, "tik_follow") or "live"),
        },
    )
    return ""


def on_parm_changed(kwargs) -> None:
    """Every loader parameter's callback."""
    update(kwargs["node"])


def element_menu(node) -> List[str]:
    """``tik_element``'s menu: the roles of the version the node resolves, flat
    ``[token, label, ...]`` as Houdini menu scripts return."""
    items = ["", "Entry element"]
    try:
        # Houdini runs this on every pane redraw: no read of every event log on the share
        # each time. update() and Reload refresh; an index without the publish yet does
        # too, at most once per MENU_RETRY_SECONDS while the same parameters keep failing
        # (nothing promoted, a missing number or role).
        try:
            record, _entry_found, _path = resolve(node, refresh=False)
        except Exception:
            state = (
                str(_value(node, "tik_publish_id") or ""),
                str(_value(node, "tik_follow") or ""),
                int(_value(node, "tik_number") or 0),
                str(_value(node, "tik_element") or ""),
            )
            missed = _MENU_MISSES.get(node.path())
            now = time.monotonic()
            if missed is not None and missed[0] == state and now - missed[1] < MENU_RETRY_SECONDS:
                return items
            _MENU_MISSES[node.path()] = (state, now)
            record, _entry_found, _path = resolve(node)
        _MENU_MISSES.pop(node.path(), None)
    except Exception:  # no publish picked yet
        return items
    for entry in _elements(record):
        role = str(entry.get("role") or "")
        if role:
            items += [role, "%s (%s)" % (role, os.path.basename(str(entry.get("path") or "")))]
    return items


# -- picking -------------------------------------------------------------------------------


def publish_choices(engine) -> Dict[str, str]:
    """``{"SEQ01/SH010/anim/Animation/hero": publish id}`` for every publish with a
    version, as ``hou.ui.selectFromTree`` paths."""
    index = engine.index
    engine.refresh()
    found = {}
    for publish in index.records("publish"):
        if index.is_deleted(publish.id) or not index.publish_versions(publish.id):
            continue
        chain = index.ancestors(publish.id)
        if any(index.is_deleted(r.id) for r in chain):  # deletion does not cascade
            continue
        names = [index.label(r.id) for r in reversed(chain) if r.kind != "project"]
        found["/".join(n.replace("/", "_") for n in names)] = publish.id
    return found


def pick(kwargs) -> Optional[str]:
    """The Pick Publish button: choose a publish from the project tree."""
    hou = _hou()
    node = kwargs["node"]
    try:
        choices = publish_choices(engine_for(project_root(node)))
    except Exception as exc:  # no project, or an engine that cannot run here
        hou.ui.displayMessage(str(exc), title="Tik Import")
        return None
    if not choices:
        hou.ui.displayMessage("This project has nothing published yet.", title="Tik Import")
        return None
    picked = hou.ui.selectFromTree(
        sorted(choices), exclusive=True, message="Pick a publish", title="Tik Import"
    )
    if not picked:
        return None
    _set(node, "tik_publish_id", choices[picked[0]])
    _set(node, "tik_label", picked[0])
    _set(node, "tik_element", "")
    update(node)
    return choices[picked[0]]


def _under(path: str, folder: str) -> bool:
    """``path`` is ``folder`` or inside it (both normcased absolute paths)."""
    return path == folder or path.startswith(folder + os.sep)


def retarget(node, abs_path: str) -> bool:
    """Make the loader read the version whose element is ``abs_path`` (the scene
    inventory's Update). A version that is not the one it follows pins it."""
    from tik_manager5.engine import stable_paths as sp

    try:
        engine = engine_for(project_root(node))
        publish_id = str(_value(node, "tik_publish_id") or "")
        wanted = os.path.normcase(os.path.abspath(abs_path))
        role = str(_value(node, "tik_element") or "")
        current, _entry_found, _path = resolve(node)
        follow = str(_value(node, "tik_follow") or "live")
        if follow in sp.BRANCH_FOLDERS:
            # The inventory hands a LIVE or PROMOTED loader its branch folder only when
            # the version wanted is the one that branch holds: it re-resolves to it.
            branch = os.path.join(
                str(engine.publishing.stable_dir(publish_id)), sp.BRANCH_FOLDERS[follow]
            )
            if _under(wanted, os.path.normcase(os.path.abspath(branch))):
                return not update(node, refresh=False)  # resolve() above refreshed
        for record in engine.index.publish_versions(publish_id, include_deleted=True):
            try:
                entry = _entry(record, role)
            except LookupError:  # this version has no such element: not the one wanted
                continue
            rel = str(entry.get("path") or "")
            # The local copy (decision 0014) or the share: either names this version.
            found = [
                os.path.normcase(os.path.abspath(str(path)))
                for path in (engine.ctx.file_path(record, rel), engine.ctx.abs_path(rel))
            ]
            if any(wanted == os.path.dirname(f) or _under(wanted, f) for f in found):
                if record.id != current.id:
                    _set(node, "tik_follow", "pinned")
                    _set(node, "tik_number", int(record.body.get("number", 0)))
                return not update(node, refresh=False)  # resolve() above refreshed
    except Exception:  # anything unknown: let the inventory bring it in again
        return False
    return False


def loaders_in_scene() -> List[Any]:
    root = _hou().node("/")
    return [n for n in root.allSubChildren(recurse_in_locked_nodes=False) if is_loader(n)]


def refresh_scene() -> int:
    """Re-resolve every LIVE and PROMOTED loader (on scene open). Returns how many.
    Each project's engine refreshes once for the pass, not once per loader: nothing
    new is read between two loaders of one pass anyway."""
    count = 0
    refreshed = {}  # id(engine) -> whether its refresh worked
    for node in loaders_in_scene():
        if str(_value(node, "tik_follow") or "live") == "pinned":
            continue
        fresh = False
        try:
            engine = engine_for(project_root(node))
        except Exception:  # no project: update() reports it on the node
            engine = None
        if engine is not None:
            if id(engine) not in refreshed:
                try:
                    engine.refresh()
                    refreshed[id(engine)] = True
                except Exception:  # update() refreshes and reports it on the node
                    refreshed[id(engine)] = False
            fresh = refreshed[id(engine)]
        update(node, refresh=not fresh)
        count += 1
    return count


# -- the asset definitions ---------------------------------------------------------------


def _templates(hou, lop: bool) -> list:
    """The loader's parameters, in order."""
    python = hou.scriptLanguage.Python
    changed = dict(
        script_callback=_CALL + "on_parm_changed(kwargs)", script_callback_language=python
    )
    follow_tokens = [t for t, _l in FOLLOW]
    follow_labels = [label for _t, label in FOLLOW]
    templates = [
        hou.StringParmTemplate(
            "tik_project",
            "Project",
            1,
            default_value=("$JOB",),
            string_type=hou.stringParmType.FileReference,
            file_type=hou.fileType.Directory,
            **changed,
        ),
        hou.ButtonParmTemplate(
            "tik_pick",
            "Pick Publish...",
            script_callback=_CALL + "pick(kwargs)",
            script_callback_language=python,
        ),
        hou.StringParmTemplate("tik_label", "Publish", 1),
        hou.StringParmTemplate("tik_publish_id", "Publish Id", 1, **changed),
        hou.StringParmTemplate(
            "tik_follow",
            "Follow",
            1,
            default_value=("live",),
            menu_items=follow_tokens,
            menu_labels=follow_labels,
            **changed,
        ),
        hou.IntParmTemplate("tik_number", "Version", 1, default_value=(1,), min=1, **changed),
        hou.StringParmTemplate(
            "tik_element",
            "Element",
            1,
            item_generator_script=_CALL + "element_menu(kwargs['node'])",
            item_generator_script_language=python,
            menu_type=hou.menuType.Normal,
            **changed,
        ),
        hou.StringParmTemplate("tik_resolved", "Reads", 1),
        hou.ButtonParmTemplate(
            "tik_reload",
            "Reload",
            script_callback=_CALL + "on_parm_changed(kwargs)",
            script_callback_language=python,
        ),
    ]
    templates[5].setConditional(hou.parmCondType.DisableWhen, "{ tik_follow != pinned }")
    # What the readers inside read (hidden).
    hidden = [LOP_READER[0]] if lop else [parm for _e, parm, _i in SOP_READERS]
    for name in hidden:
        templates.append(hou.StringParmTemplate(name, name, 1))
    if not lop:
        templates.append(hou.IntParmTemplate("tik_reader", "tik_reader", 1))
    for template in templates[-len(hidden) - (0 if lop else 1) :]:
        template.hide(True)
    return templates


def _define(hou, subnet, type_name: str, label: str, path: str, lop: bool):
    asset = subnet.createDigitalAsset(
        name=type_name,
        hda_file_name=path,
        description=label,
        min_num_inputs=1 if lop else 0,
        max_num_inputs=1 if lop else 0,
        ignore_external_references=True,
    )
    definition = asset.type().definition()
    group = definition.parmTemplateGroup()
    for template in _templates(hou, lop):
        group.append(template)
    definition.setParmTemplateGroup(group)
    definition.setIcon("MISC_python")
    # New nodes resolve as soon as they are dropped (``tik_project`` is ``$JOB``).
    definition.addSection("OnCreated", "kwargs['node'].parm('tik_resolved').set('Pick a publish.')")
    definition.setExtraFileOption("OnCreated/IsPython", True)
    return asset


def build_assets(otls_dir: str) -> str:
    """Build both loader definitions into ``<otls_dir>/tik_manager5_loaders.hda`` and
    install that file. Runs in Houdini (or hython). Returns the file's path."""
    hou = _hou()
    if not os.path.isdir(otls_dir):
        os.makedirs(otls_dir)
    path = os.path.join(otls_dir, ASSET_FILE).replace("\\", "/")
    scratch = hou.node("/obj").createNode("geo", node_name="__tik_build_loaders")
    stage = hou.node("/stage") or hou.node("/").createNode("lopnet", "stage")
    lop_net = None
    try:
        for child in list(scratch.children()):
            child.destroy()
        sop = scratch.createNode("subnet", node_name="tik_sop_import")
        switch = sop.createNode("switch", node_name="element_switch")
        switch.parm("input").setExpression('ch("../tik_reader")')
        for _extensions, parm, index in SOP_READERS:
            name, kind, file_parm = SOP_INNER[parm]
            reader = sop.createNode(kind, node_name=name)
            reader.parm(file_parm).set('`chs("../%s")`' % parm)
            switch.setInput(index, reader)
        output = sop.createNode("output", node_name="OUT")
        output.setInput(0, switch)
        sop.layoutChildren()
        _define(hou, sop, SOP_TYPE, "Tik Import", path, lop=False)

        lop_net = stage.createNode("subnet", node_name="tik_lop_import")
        inside = lop_net.indirectInputs()[0] if lop_net.indirectInputs() else None
        reference = lop_net.createNode("reference", node_name=LOP_READER[1])
        reference.parm(LOP_READER[2]).set('`chs("../%s")`' % LOP_READER[0])
        if inside is not None:
            reference.setInput(0, inside)
        out = lop_net.node("output0") or lop_net.createNode("output", node_name="output0")
        out.setInput(0, reference)
        lop_net.layoutChildren()
        _define(hou, lop_net, LOP_TYPE, "Tik Import (LOP)", path, lop=True)
    finally:
        for node in (scratch, lop_net):
            try:
                if node is not None:
                    node.destroy()
            except Exception:  # turned into an asset instance and gone with it
                pass
    hou.hda.installFile(path)
    return path


def user_otls_dir() -> str:
    hou = _hou()
    pref = os.environ.get("HOUDINI_USER_PREF_DIR") or hou.getenv("HOUDINI_USER_PREF_DIR")
    if not pref:
        raise RuntimeError("HOUDINI_USER_PREF_DIR is not set")
    return os.path.join(pref, "otls")


def ensure_assets(otls_dir: Optional[str] = None, build: bool = True) -> str:
    """Install the loader definitions, building them first when they are missing or
    older than this file's ``ASSET_VERSION``. Returns the file's path, or "" when they
    are missing and ``build`` is false."""
    hou = _hou()
    folder = otls_dir or user_otls_dir()
    path = os.path.join(folder, ASSET_FILE).replace("\\", "/")
    if os.path.isfile(path):
        names = [d.nodeTypeName() for d in hou.hda.definitionsInFile(path)]
        if SOP_TYPE in names and LOP_TYPE in names:
            hou.hda.installFile(path)
            return path
    if not build:
        return ""
    return build_assets(folder)
