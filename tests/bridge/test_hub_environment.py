"""The hub started from a DCC must not inherit the DCC's own Qt settings."""

from tik_bridge.session import hub_environment


def test_mayas_qt_settings_do_not_reach_the_hub():
    env = hub_environment(
        {
            "QT_QPA_PLATFORM": "windows:darkmode=0",
            "QT_ENABLE_HIGHDPI_SCALING": "0",
            "PYTHONHOME": "C:/Maya/Python",
            "PATH": "x",
        }
    )
    assert env == {"PATH": "x"}


def test_other_platform_options_are_kept():
    env = hub_environment({"QT_QPA_PLATFORM": "windows:fontengine=freetype,darkmode=0"})
    assert env["QT_QPA_PLATFORM"] == "windows:fontengine=freetype"
    assert hub_environment({"QT_QPA_PLATFORM": "offscreen"})["QT_QPA_PLATFORM"] == "offscreen"
