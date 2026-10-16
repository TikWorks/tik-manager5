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

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from typing import List

from tik_bridge.handlers.trigger3 import Trigger3Handler
from tik_bridge.trigger3_setup.provider import session_for

__all__ = ["ACTION_NAME", "action_class", "register"]

ACTION_NAME = "tik_publish"


def _session(ctx, publish_set=None):
    path = getattr(getattr(ctx, "session", None), "file_path", None)
    if path is None:
        return None
    from tik.trigger import vcs

    handler = Trigger3Handler(vcs.host, publish_set=publish_set, session_path=str(path))
    return session_for(str(path), handler)


def action_class():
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
            session = _session(ctx, publish_set)
            if session is None:
                raise ActionExecutionError("tik_publish: the session is not saved")
            result = session.publish(self.notes or "Published by Trigger")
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

    return register_action(ACTION_NAME, category="finish", icon="tik_publish", scope="publish")(
        action_class()
    )
