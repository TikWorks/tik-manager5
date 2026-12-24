"""The two plugins of the demo show that the pictures of an advanced publish use.

``shoot_advanced.py`` copies this file into the demo project's ``.tik/plugins``. They are
stand-ins: they show what a studio's own plugins look like in the hub, and do no real work.
Both say that they need the ``usd`` file (``requires``), which the USD extract writes.
"""

from tik_manager5.plugins import Extractor, Setting, ValidationResult, Validator


class UsdCheck(Validator):
    """Opens the published USD file and looks for broken references."""

    name = "usd_check"
    label = "USD Check"
    dcc = "maya"
    target = "package"
    requires = ("usd",)
    enabled_by_default = False

    def check(self, context):
        return ValidationResult.ok()


class UsdCheckHoudini(UsdCheck):
    __doc__ = UsdCheck.__doc__
    name, label = UsdCheck.name, UsdCheck.label
    dcc = "houdini"


class UsdPreview(Extractor):
    """Makes a movie of the published USD file, so the review shows what was published."""

    name = "usd_preview"
    label = "Preview from USD"
    dcc = "maya"
    role = "preview"
    extensions = (".mp4",)
    requires = ("usd",)
    optional = True
    settings = {
        "camera": Setting("", label="Camera", placeholder="Shot camera"),
        "sub_steps": Setting(2, label="Sub steps", minimum=1, maximum=8),
        "display_huds": Setting(True, label="Show HUDs"),
    }

    def extract(self, output_dir, context):
        return []


class UsdPreviewBlender(UsdPreview):
    __doc__ = UsdPreview.__doc__
    name, label = UsdPreview.name, UsdPreview.label
    dcc = "blender"
