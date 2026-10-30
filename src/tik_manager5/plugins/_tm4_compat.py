"""Stand-ins for the TM4 base classes unmodified TM4 plugins import.

A TM4 plugin starts with ``from tik_manager4.dcc.extract_core import ExtractCore``
(or ``validate_core.ValidateCore``, ``ingest_core.IngestCore``) and relies on
the attributes and helpers those bases set up. TM5 does not ship or import
tik_manager4; :func:`tik_manager5.plugins.tm4_adapter.install_compat_modules` registers
these classes under the TM4 module names instead.

The behaviour follows TM4 4.x (``tik_manager4/dcc/*_core.py``,
``core/settings.py``, ``objects/metadata.py``): same attribute names, same
states, same output naming, same "catch, log and set state" error handling.
Only what plugins touch is reproduced. Kept to Python 3.9 syntax.
"""

from __future__ import annotations

import copy
import logging
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core.files import bundle_files

__all__ = ["Metaitem", "Metadata", "Settings", "ValidateCore", "ExtractCore", "IngestCore"]

LOG = logging.getLogger("tik_manager5.plugins.tm4")


def _module_stem(cls: type) -> str:
    module = sys.modules.get(cls.__module__)
    module_file = getattr(module, "__file__", None)
    if module_file:
        return Path(module_file).resolve().stem
    return cls.__module__.rsplit(".", 1)[-1]


# -- objects/metadata.py ------------------------------------------------------


@dataclass
class Metaitem:
    value: Any
    overridden: bool


class Metadata(dict):
    """TM4's metadata: a dict of key -> :class:`Metaitem`."""

    def __init__(self, data_dictionary: dict | None = None):
        super().__init__()
        for key, val in (data_dictionary or {}).items():
            self.add_item(key, val)

    def add_item(self, key: str, value: Any, overridden: bool = False) -> Metaitem:
        self[key] = Metaitem(value, overridden=overridden)
        return self[key]

    def get_all_items(self):
        for key, val in self.items():
            yield key, val.value

    def get_value(self, key: str, fallback_value: Any = None) -> Any:
        if key in self:
            return self[key].value
        return fallback_value

    def is_overridden(self, key: str) -> bool:
        return self[key].overridden if key in self else False

    def override(self, data_dictionary: dict) -> None:
        for key, data in data_dictionary.items():
            self[key] = Metaitem(data, overridden=True)

    def copy(self) -> Metadata:
        return Metadata(dict(self.get_all_items()))

    def exists(self, key: str) -> bool:
        return key in self


# -- core/settings.py (the in-memory part) -------------------------------------


class Settings:
    """TM4's settings holder, without the file I/O plugins never use."""

    def __init__(self, file_path: str | None = None):
        self._filepath = file_path
        self._original_value: dict = {}
        self._current_value: dict = {}

    @property
    def keys(self) -> list:
        return list(self._current_value.keys())

    @property
    def values(self) -> list:
        return list(self._current_value.values())

    @property
    def properties(self) -> dict:
        return self._current_value

    def initialize(self, data: dict | None) -> None:
        self._current_value = dict(data or {})
        self._original_value = copy.deepcopy(self._current_value)

    def update(self, data: Any, add_missing_keys: bool = False) -> None:
        if isinstance(data, Settings):
            data = data.get_data()
        if add_missing_keys:
            self._current_value.update(data)
        else:
            for key in self._current_value.keys() & data.keys():
                self._current_value[key] = data[key]

    def is_settings_changed(self) -> bool:
        return self._current_value != self._original_value

    def reset_settings(self) -> None:
        self._current_value = copy.deepcopy(self._original_value)

    def edit_property(self, key: str, val: Any) -> None:
        self._current_value[key] = val

    def edit_sub_property(self, sub_keys: list, new_val: Any) -> None:
        val = self._current_value
        for key in sub_keys[:-1]:
            val = val[key]
        val[sub_keys[-1]] = new_val

    def add_property(self, key: str, val: Any, force: bool = True) -> bool:
        if key in self._current_value and not force:
            return False
        self._current_value[key] = val
        return True

    def delete_property(self, key: str) -> None:
        self._current_value.pop(key)

    def get_property(self, key: str, default: Any = None) -> Any:
        return self._current_value.get(key, default)

    def get(self, key: str, default: Any = None) -> Any:
        return self._current_value.get(key, default)

    def get_sub_property(self, sub_keys: list) -> Any:
        val = self._current_value
        for key in sub_keys:
            val = val[key]
        return val

    def set_data(self, data: dict) -> None:
        self._current_value = data

    def get_data(self) -> dict:
        return self._current_value

    def copy_data(self) -> dict:
        return copy.deepcopy(self._current_value)

    def apply_settings(self, force: bool = False) -> bool:
        # Plugins never persist settings; TM5 records them in the publish version instead.
        return False

    def __repr__(self) -> str:
        return str(self._current_value)


# -- dcc/validate_core.py ------------------------------------------------------


class ValidateCore:
    nice_name: str = ""
    checked_by_default: bool = True
    name: str = ""

    def __init__(self, *args: Any, **kwargs: Any):
        self._args = args
        self._kwargs = kwargs
        self.ignorable = True
        self.autofixable = False
        self.selectable = False
        self._metadata: Metadata = Metadata()
        self.collection: list = []
        self._state = "idle"
        self._fail_message = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        cls.name = _module_stem(cls)
        super().__init_subclass__(**kwargs)

    @property
    def state(self) -> str:
        return self._state

    @property
    def fail_message(self) -> str:
        return self._fail_message

    @property
    def metadata(self) -> Metadata:
        return self._metadata

    @metadata.setter
    def metadata(self, metadata: Metadata) -> None:
        self._metadata = metadata

    def reset(self) -> None:
        self._state = "idle"
        self._fail_message = ""

    def failed(self, msg: str = "") -> None:
        self._state = "failed"
        self._fail_message = msg

    def passed(self) -> None:
        self._state = "passed"

    def ignored(self, msg: str = "") -> None:
        if not self.ignorable:
            raise ValueError("Validation is not ignorable.")
        self._state = "ignored"

    def collect(self) -> None:
        pass

    def validate(self) -> None:
        pass

    def fix(self) -> None:
        pass

    def select(self) -> None:
        pass

    def info(self) -> None:
        pass


# -- dcc/extract_core.py -------------------------------------------------------


class ExtractCore:
    nice_name: str = ""
    color: tuple = (255, 255, 255)
    optional: bool = False
    bundled: bool = False
    bundle_match_id = 0
    name: str = ""

    def __init__(self, exposed_settings: dict | None = None, global_exposed_settings=None):
        self.global_exposed_settings_ui: dict = global_exposed_settings or {}
        self.exposed_settings_ui: dict = exposed_settings or {}
        global_data, settings_data = self.process_settings()
        self._extension = ""
        self._extract_folder = ""
        self._category = ""
        self._state = "idle"
        self._extract_name = ""
        self._version_string = ""
        self._enabled = True
        self._message = ""
        self._metadata: Metadata = Metadata()
        self.category_functions: dict = {}
        self.global_settings = Settings()
        self.global_settings.set_data(global_data)
        self.settings: dict = {}
        self._bundle_info: dict = {}
        for key, value in settings_data.items():
            _settings = Settings()
            _settings.set_data(value)
            self.settings[key] = _settings
        self.live_status = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        cls.name = _module_stem(cls)
        super().__init_subclass__(**kwargs)

    def process_settings(self) -> tuple:
        global_data = {k: d["value"] for k, d in self.global_exposed_settings_ui.items()}
        settings_data = {
            key: {sub_key: sub["value"] for sub_key, sub in data.items()}
            for key, data in self.exposed_settings_ui.items()
        }
        return global_data, settings_data

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, enabled: bool) -> None:
        self._enabled = enabled

    @property
    def extract_name(self) -> str:
        return self._extract_name

    @extract_name.setter
    def extract_name(self, name: str) -> None:
        self._extract_name = name

    @property
    def version_string(self) -> str:
        return self._version_string

    @version_string.setter
    def version_string(self, value: str) -> None:
        self._version_string = value

    @property
    def extension(self) -> str:
        return self._extension

    @extension.setter
    def extension(self, extension: str) -> None:
        self._extension = extension

    @property
    def bundle_info(self) -> dict:
        return self._bundle_info

    @bundle_info.setter
    def bundle_info(self, bundle_info: dict) -> None:
        self._bundle_info = bundle_info

    @property
    def extract_folder(self) -> str:
        return self._extract_folder

    @extract_folder.setter
    def extract_folder(self, folder_path: str) -> None:
        path = Path(folder_path)
        path.mkdir(parents=True, exist_ok=True)
        self._extract_folder = str(path)

    @property
    def category(self) -> str:
        return self._category

    @category.setter
    def category(self, category: str) -> None:
        self._category = category

    @property
    def state(self) -> str:
        return self._state

    @property
    def message(self) -> str:
        return self._message

    def set_message(self, message: str) -> None:
        self._message = message

    @property
    def metadata(self) -> Metadata:
        return self._metadata

    @metadata.setter
    def metadata(self, metadata: Metadata) -> None:
        # Metadata keys matching a setting override that setting (TM4 rule).
        for global_key in self.global_settings.keys:
            if metadata.exists(global_key):
                value = metadata.get_value(global_key)
                self.global_settings.edit_property(global_key, value)
                self.global_exposed_settings_ui[global_key]["value"] = value
        for category_key in self.settings:
            for setting_key in self.settings[category_key].keys:
                if metadata.exists(setting_key):
                    value = metadata.get_value(setting_key)
                    self.settings[category_key].edit_property(setting_key, value)
                    self.exposed_settings_ui[category_key][setting_key]["value"] = value
        self._metadata = metadata

    def extract(self) -> None:
        func = self.category_functions.get(self.category, self._extract_default)
        try:
            func()
            self._state = "success"
            if self.bundled and not self._bundle_info:
                self._collect_bundle_info()
        except Exception:
            LOG.exception("Error while extracting %s to %s", self.name, self.extract_folder)
            self._state = "failed"
            self._message = traceback.format_exc()

    def _extract_default(self) -> None:
        pass

    def resolve_output(self) -> str:
        stem = f"{self.name.upper()}_{self._extract_name}_{self.version_string}"
        if self.bundled:
            return (Path(self.extract_folder) / stem).as_posix()
        return (Path(self.extract_folder) / f"{stem}{self.extension}").as_posix()

    def _collect_bundle_info(self) -> None:
        # TM4 groups frame sequences with fileseq; this lists files one by one.
        self._bundle_info = {}
        root = Path(self.resolve_output())
        if not root.is_dir():
            return
        for path in bundle_files(root):
            self._bundle_info[path.stem] = {
                "extension": path.suffix,
                "path": path.relative_to(root).as_posix(),
                "sequential": False,
            }


# -- dcc/ingest_core.py --------------------------------------------------------


class IngestCore:
    nice_name: str = ""
    valid_extensions: list = []
    importable: bool = True
    referencable: bool = True
    bundle: bool = False
    bundle_match_id = 0
    name: str = ""

    def __init__(self):
        self._category = ""
        self._status = "idle"
        self._file_path = ""
        self._namespace = ""
        self._metadata: Metadata = Metadata()
        self.category_functions: dict = {}
        self.category_reference_functions: dict = {}
        self.sequential = False
        self.last_error = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        cls.name = _module_stem(cls)
        super().__init_subclass__(**kwargs)

    @property
    def category(self) -> str:
        return self._category

    @category.setter
    def category(self, category: str) -> None:
        self._category = category

    @property
    def state(self) -> str:
        return self._status

    @property
    def ingest_path(self) -> str:
        return self._file_path

    @ingest_path.setter
    def ingest_path(self, ingest_path: str) -> None:
        path = Path(ingest_path)
        if self.sequential:
            raise ValueError("Sequential ingest paths need fileseq, which TM5 does not ship.")
        if not path.is_file():
            raise ValueError(f"Path is not a file: {ingest_path}")
        if path.suffix not in self.valid_extensions:
            raise ValueError(f"File extension not valid: {path.suffix}")
        self._file_path = ingest_path

    @property
    def namespace(self) -> str:
        return self._namespace

    @namespace.setter
    def namespace(self, namespace: str) -> None:
        self._namespace = namespace

    @property
    def metadata(self) -> Metadata:
        return self._metadata

    @metadata.setter
    def metadata(self, metadata: Metadata) -> None:
        self._metadata = metadata

    def bring_in(self) -> None:
        self._run(self.category_functions.get(self.category, self._bring_in_default))

    def reference(self) -> None:
        self._run(self.category_reference_functions.get(self.category, self._reference_default))

    def _run(self, func: Any) -> None:
        try:
            func()
            self._status = "success"
        except Exception:
            LOG.exception("Error while ingesting %s", self._file_path)
            self.last_error = traceback.format_exc()
            self._status = "failed"

    def _bring_in_default(self) -> None:
        LOG.warning("Bring in not implemented for %s", self.name)

    def _reference_default(self) -> None:
        LOG.warning("Reference not implemented for %s", self.name)
