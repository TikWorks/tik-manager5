"""What the hub's colours mean, and the words that always go with them (TM5-173).

TM4 marked items by colour alone, and its yellow meant different things in different
panes. Here every status has a tone, each tone has one meaning in every pane, and a status
is always shown as words in that tone (a badge, a chip), never as colour alone:

* ``live`` (green): live and current now: the live publish version, a connected tracker or
  relay, someone has the work open;
* ``info`` (cyan): something to know, nothing to do: published, where a value comes from,
  the studio, the person;
* ``promoted`` (gold): the promoted publish version, and only that;
* ``warning`` (amber): worth a look, nothing is broken: not the latest version, inputs
  behind their live publish, edits that conflict, changes not applied yet, something not
  set up;
* ``danger`` (red): broken, refused or gone: deleted, offline, unreachable, failed, a
  project that belongs to another studio;
* ``muted`` (grey): off or not there: never published, omitted, no tracker, no relay.

Orange, the brand accent, marks the selection and the main action; it is never a status.
No Qt here: the delegates, the details and the chips all read these tables.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "BADGES",
    "LEGEND",
    "TONES",
    "badge",
    "badges_tooltip",
    "person_chip",
    "project_chip",
    "relay_chip",
    "studio_chip",
    "studio_status_chip",
    "whoami_chip",
    "tone_colors",
    "tracker_tone",
]

#: Tone -> (palette key of the words, palette key of the fill).
TONES: dict[str, tuple[str, str]] = {
    "live": ("live", "live_soft"),
    "info": ("contrast", "contrast_soft"),
    "promoted": ("promoted", "promoted_soft"),
    "warning": ("warning", "warning_soft"),
    "danger": ("danger", "danger_soft"),
    "muted": ("muted", "hover"),
}

#: (tone, colour, meaning, examples): Help > Colours and Badges.
LEGEND: tuple[tuple[str, str, str, str], ...] = (
    (
        "live",
        "Green",
        "Live and current now.",
        "live publish version · open by someone · tracker or relay connected",
    ),
    (
        "info",
        "Cyan",
        "Good to know; nothing to do.",
        "published · DCC · studio · who you are · where a setting comes from · at studio · "
        "not here yet",
    ),
    ("promoted", "Gold", "The promoted publish version.", "promoted"),
    (
        "warning",
        "Amber",
        "Worth a look; nothing is broken.",
        "not latest · inputs behind · conflict · not applied yet · studio not set up · "
        "local (not sent) · on another machine (not sent) · changed since sent",
    ),
    (
        "danger",
        "Red",
        "Broken, refused or gone.",
        "deleted · offline · unreachable · sync failed · belongs to another studio · lost · "
        "missing",
    ),
    (
        "muted",
        "Grey",
        "Off, or not there.",
        "unpublished · omitted · no tracker · no relay",
    ),
)

#: Badge key -> (words, tone, what it means).
BADGES: dict[str, tuple[str, str, str]] = {
    "published": ("published", "info", "A publish version was made from it."),
    "never_published": ("unpublished", "muted", "Nothing was ever published from this work."),
    "live": ("live", "live", "The publish version everyone gets: its publish's live one."),
    "promoted": ("promoted", "promoted", "The publish version promoted for review or delivery."),
    "not_latest": (
        "not latest",
        "warning",
        "A newer version of this work exists; whoever has this one open is behind.",
    ),
    "inputs_behind": (
        "inputs behind",
        "warning",
        "Inputs it used are no longer their publish's live version (Dependencies...).",
    ),
    "conflict": ("conflict", "warning", "Edited at the same time by two people."),
    "deleted": ("deleted", "danger", "Deleted: hidden for everyone; its files stay."),
    # Where a version's file is, with Localization (decision 0014, TM5-135). The words
    # come from the engine ("On ANIL-PC (not sent)"); the tone and meaning from here.
    "at_studio": (
        "At studio",
        "info",
        "Saved on a machine, then sent: the file is in the project folder.",
    ),
    "local": (
        "Local (not sent)",
        "warning",
        "Saved on this machine only. Send to Studio when it is needed.",
    ),
    "dirty": ("Changed since sent", "warning", "Saved again on this machine after it was sent."),
    "elsewhere": (
        "On another machine (not sent)",
        "warning",
        "Saved on another machine and not sent yet. Ask to Send asks its owner.",
    ),
    "not_here_yet": (
        "Not here yet",
        "info",
        "Sent, but a synced folder has not copied it to this machine yet.",
    ),
    "lost": ("Lost", "danger", "Its file was declared lost (a dead disk): it can never be opened."),
    "missing": ("Missing", "danger", "Its file is not where it should be."),
}


def tone_colors(tone: str) -> tuple[str, str]:
    """The palette keys (words, fill) of ``tone``; muted for an unknown one."""
    return TONES.get(tone, TONES["muted"])


def badge(key: str, text: str | None = None) -> tuple[str, str, str]:
    """``(words, palette key of the words, palette key of the fill)``, the rows' badge
    tuple, for ``key`` of :data:`BADGES`; ``text`` replaces the words ("2 inputs behind")."""
    words, tone, _meaning = BADGES[key]
    fg, bg = tone_colors(tone)
    return (text or words, fg, bg)


def badges_tooltip(keys: list[str]) -> str:
    """One line per badge: what it means, for the row's tooltip."""
    return "\n".join(f"{BADGES[k][0]}: {BADGES[k][2]}" for k in keys if k in BADGES)


# -- the header's chips -----------------------------------------------------------------------
# Each returns (words, tone, tooltip).


def project_chip(name: str, root: str) -> tuple[str, str, str]:
    tip = f"{root}\nClick to copy the path, show the folder or open the project's settings"
    return (name or "No project", "info" if root else "muted", tip)


def studio_chip(where: dict[str, Any] | None, binding: dict[str, Any] | None = None):
    """The studio the project's settings come from. ``where`` is ``settings.get``'s
    ``where.studio`` (``{folder, exists}`` or None) plus ``reachable``, whether the folder
    is there (``exists`` only says whether its settings store is). ``binding`` is the
    project's studio lock when the engine reports one: ``{state: bound | unbound |
    foreign, name?, owner?}``."""
    import os

    folder = str((where or {}).get("folder") or "")
    name = str((binding or {}).get("name") or os.path.basename(folder.rstrip("/\\")) or "")
    state = str((binding or {}).get("state") or "")
    if state == "foreign":
        owner = (binding or {}).get("owner") or "another studio"
        return (
            f"Belongs to {owner}",
            "danger",
            f"This project is bound to {owner}, not to {name or 'this studio'}: it opens "
            "read-only here.",
        )
    if state == "unbound":
        return (
            f"{name or 'Studio'}: unbound",
            "warning",
            "The project is not bound to a studio yet; any studio's settings apply.",
        )
    if not folder:
        return ("No studio", "muted", "No studio folder: set one in Settings > User > General.")
    reachable = (where or {}).get("reachable", (where or {}).get("exists"))
    if not reachable:
        return (
            f"{name}: not reachable",
            "danger",
            f"The studio folder {folder} cannot be reached; its settings fall back to defaults.",
        )
    if not (where or {}).get("exists"):
        return (f"Studio {name}", "info", f"{folder}\nNo studio settings saved there yet.")
    return (f"Studio {name}", "info", f"Studio settings come from {folder}")


def tracker_tone(status: dict[str, Any] | None) -> str:
    state = (status or {}).get("state")
    if not status or state == "not_linked":
        return "muted"
    if state in ("offline", "login", "failed"):
        return "danger"
    if state == "busy":
        return "warning"
    return "live"


_RELAY = {
    "off": ("No relay", "muted"),
    "connected": ("Relay connected", "live"),
    "unreachable": ("Relay unreachable", "danger"),
    "rejected": ("Relay refused this machine", "danger"),
    "no_secret": ("Relay: no secret here", "warning"),
    "offline": ("Relay: offline mode", "warning"),
}


def relay_chip(status: dict[str, Any] | None) -> tuple[str, str, str]:
    """``relay.status`` as a chip; None (not asked yet, or an older engine): no relay."""
    state = str((status or {}).get("state") or "off")
    words, tone = _RELAY.get(state, (f"Relay: {state}", "warning"))
    message = str((status or {}).get("message") or "")
    url = (status or {}).get("url")
    tip = message or "Version numbers come from claim files alone; no relay is set up."
    if url:
        tip = f"{url}\n{tip}"
    return (words, tone, tip)


def person_chip(principal: dict[str, Any] | None, role: str | None = None):
    """Who the hub acts as, with their role (``project.open``'s ``role`` when the engine
    reports one, else the principal's type)."""
    principal = principal or {}
    name = str(principal.get("name") or principal.get("id") or "Unknown")
    role = str(role or principal.get("role") or principal.get("type") or "")
    words = f"{name} · {role}" if role else name
    return (
        words,
        "info",
        f"You act as {principal.get('id') or name}" + (f" ({role})" if role else ""),
    )


# -- the studio and person chips from the studio binding and roles (TM5-121..124) ---------


def studio_status_chip(status: dict[str, Any] | None) -> tuple[str, str, str]:
    """``studio.show`` (the studio that applies, with the open project's ``choice``) as a
    chip: ``Studio X · 3f9a1c`` in the engine's own words, so the hub and the DCC panel say
    the same. Danger when the project's studio is not found here (read-only), the folder is
    offline or the studio store is damaged; muted when no studio applies."""
    from tik_manager5.engine.access import studio_chip as engine_studio_chip

    choice = (status or {}).get("choice") or {}
    if status and choice.get("locked"):
        words = f"{status.get('name') or 'Studio'} · {status.get('short_uid', '')} · not found"
    else:
        words = engine_studio_chip(status)
    lines = [str(choice.get("text") or "")]
    if not lines[0]:
        lines[0] = _studio_state_text(status)
    if status:
        lines.append(str(status.get("folder", "")))
        if status.get("uid"):
            lines.append(f"Studio id {status['uid']}")
    tip = "\n".join(line for line in lines if line)
    if not status or (not status.get("exists") and status.get("reachable", True)):
        tone = "muted"
    elif choice.get("locked") or choice.get("refused") or status.get("damaged"):
        tone = "danger"
    elif not status.get("reachable"):
        tone = "danger"
    else:
        tone = "info"
    return (words, tone, tip)


def _studio_state_text(status: dict[str, Any] | None) -> str:
    if not status:
        return "No studio: built-in settings"
    if not status.get("reachable"):
        return "Offline: the studio folder cannot be reached"
    if status.get("damaged"):
        return "Damaged: a studio store without its studio record"
    if not status.get("exists"):
        return "Not a studio yet"
    if not status.get("writable"):
        return "Online, read-only for you"
    return "Online"


def whoami_chip(whoami: dict[str, Any] | None) -> tuple[str, str, str]:
    """``access.whoami`` as the person chip: ``Anil Yilmaz · Artist · Guardrails``, the
    person's role in the open project (never the principal's type) and the access mode.
    Danger when TIK_USER or --user, not the login, named the person; amber for a newcomer
    the studio does not know yet."""
    if not whoami:
        return ("", "muted", "")
    from tik_manager5.engine.access import MODE_SHORT

    principal = whoami.get("principal") or {}
    parts = [str(principal.get("name") or principal.get("id") or "Unknown")]
    if whoami.get("role"):
        parts.append(str(whoami["role"]))
    mode = whoami.get("mode") or "open"
    if mode != "open" or whoami.get("role"):
        parts.append(MODE_SHORT.get(mode, mode))
    identity = whoami.get("identity") or {}
    source = identity.get("source")
    words = " · ".join(parts)
    lines = [str(whoami.get("mode_label") or "")]
    tone = "info"
    if source == "requested":
        words += " · not your login"
        tone = "danger"
        lines.append(
            f"Named by TIK_USER or --user, not by your login ({identity.get('login')}): "
            "only open mode honours that."
        )
    elif source == "newcomer":
        words += " · newcomer"
        tone = "warning"
        lines.append(
            f"The studio does not know your login ({identity.get('login')} on "
            f"{identity.get('host')}) yet: ask an owner to add you."
        )
    elif source == "person":
        lines.append(f"Your login {identity.get('login')} is bound to this person.")
    elif source == "login":
        lines.append("No studio applies: you act as your login.")
    return (words, tone, "\n".join(line for line in lines if line))
