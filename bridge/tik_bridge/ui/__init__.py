"""The in-DCC main window, laid out and styled as Tik Manager 4's main UI.

``main_window.TikMainWindow`` is the window; ``dialogs`` holds Set Project, Create New
Project, Save New Work, Increment Version, Publish Scene and the structure dialogs;
``widgets`` the small parts (buttons, headers, filters) they share. The theme in ``theme/``
(``tikManager.qss`` and its icons) comes from Tik Manager 4.

Importing this package never needs Qt; building a window does (``tik_bridge.qt``).
Python 3.9 syntax.
"""
