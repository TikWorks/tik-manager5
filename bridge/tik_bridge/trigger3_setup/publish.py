"""Trigger's **Tik Publish** action (TM4's ``plugins/tik_publish``): publish what Trigger
built (the session bundle, the guides and the rig) into the Tik Manager work the session
is a version of.

Better than TM4: the publish is an ordinary TM5 publish through a :class:`Session` over
a :class:`Trigger3Handler` that carries Trigger's publish set, so the extracts copy what
Trigger built instead of building again. TM4 patched the publisher's private extractor
list, reserved a publish slot by hand and cleaned up a failed one itself (its discard
broke on a bundle folder); here a failed publish leaves nothing behind because the
engine commits a publish version only when every extract worked. The session handed to
the action is the one published: TM4 required it to be the one Trigger's host held.

A published rig depends only on publish versions: before the rig, every work version
its fields name is published as data (``tik.trigger.actions.publish.data``, through the
``tik_manager`` provider's ``check`` and ``publish_data``; an unchanged one keeps its
publish version), the published copy of the ``.tr`` names those pinned and every LIVE
or PROMOTED field pinned to the version it resolves to now, so a publish and its
dependencies are frozen in time. Every version the copy reads is an input of the rig's
publish version (the Source element's ``inputs``), which Open as built pins back (for a
publish made before the copy was pinned). TM5 cannot commit several publishes as one,
so a rig publish failing after its data was published leaves those data publishes: they
are valid publishes.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from typing import List

from tik_bridge.handlers.trigger3 import Trigger3Handler
from tik_bridge.trigger3_setup import provider as tik_provider
from tik_bridge.trigger3_setup.provider import session_for

__all__ = ["ACTION_NAME", "action_class", "register"]

ACTION_NAME = "tik_publish"


def _session(ctx, publish_set=None, inputs=()):
    path = getattr(getattr(ctx, "session", None), "file_path", None)
    if path is None:
        return None
    from tik.trigger import vcs

    handler = Trigger3Handler(
        vcs.host, publish_set=publish_set, session_path=str(path), inputs=inputs
    )
    return session_for(str(path), handler)


def action_class():
    from tik.trigger.actions.publish.data import publish_dependencies
    from tik.trigger.actions.publish.publish import PublishAction
    from tik.trigger.core.exceptions import ActionExecutionError

    class TikPublish(PublishAction):
        """Publish to Tik Manager: the session bundle, the rig scene and the guides."""

        label = "Tik Publish"

        def validate(self, ctx) -> List[str]:
            problems = list(super().validate(ctx) or [])
            if problems:
                return problems
            session = _session(ctx)
            if session is None or session.context() is None:
                return ["tik_publish: the session is not saved in a Tik Manager work"]
            return []

        def deliver(self, publish_set, ctx) -> None:
            if _session(ctx) is None:
                raise ActionExecutionError("tik_publish: the session is not saved")
            notes = self.notes or "Published by Trigger"
            vcs = tik_provider.provider()
            try:
                publish_dependencies(publish_set, vcs, notes, ctx.log)
                inputs = vcs.input_ids(getattr(publish_set, "inputs", ()) or ())
            except ActionExecutionError as error:
                raise ActionExecutionError("tik_publish: %s" % error) from error
            except Exception as error:  # noqa: BLE001 - Tik Manager's refusal, named
                raise ActionExecutionError(
                    "tik_publish: %s" % (str(error) or type(error).__name__)
                ) from error
            session = _session(ctx, publish_set, inputs)
            result = session.publish(notes)
            if not result.ok:
                raise ActionExecutionError(
                    "tik_publish: " + "\n".join([result.message] + list(result.details))
                )
            body = result.publish_version.body
            ctx.log("Published to Tik Manager: v%03d" % int(body.get("number", 0)))

    return TikPublish


def register():
    """Register the action with Trigger (the installed plugin file calls this)."""
    from tik.trigger.core import register_action

    from tik_bridge import icons

    # The TIK logo, from the one icon folder (Trigger takes an absolute icon file).
    return register_action(
        ACTION_NAME, category="delivery", icon=icons.path(icons.HUB), scope="publish"
    )(action_class())
