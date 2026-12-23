"""JSON-RPC error codes and the mapping from engine exceptions to them.

Every error object carries ``data.type`` (the exception class name, stable) and
``message`` (a human sentence). Clients switch on ``code`` for broad handling
and on ``data.type`` for the exact case. Tracebacks never reach the client.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core import errors as core
from tik_manager5.core.settings import InvalidSetting
from tik_manager5.engine import errors as engine_errors
from tik_manager5.inbox.submissions import SubmissionError
from tik_manager5.plugins.api import Veto
from tik_manager5.seats import errors as seats
from tik_manager5.trackers import port as trackers
from tik_manager5.workflows.model import WorkflowConflict, WorkflowError

__all__ = [
    "PARSE_ERROR",
    "INVALID_REQUEST",
    "METHOD_NOT_FOUND",
    "INVALID_PARAMS",
    "INTERNAL_ERROR",
    "TIK_ERROR",
    "PERMISSION_DENIED",
    "INCREMENT_VERSION_REQUIRED",
    "RECORD_NOT_FOUND",
    "RECORD_NOT_READY",
    "RECORD_EXISTS",
    "NAME_COLLISION",
    "INVALID_VALUE",
    "CLAIM_COLLISION",
    "CLAIM_NOT_OWNED",
    "POINTER_CONFLICT",
    "STORE_BUSY",
    "SCHEMA_TOO_NEW",
    "PUBLISH_ERROR",
    "DCC_MISMATCH",
    "UNKNOWN_HANDLE",
    "TRACKER_ERROR",
    "TRACKER_AUTH",
    "TRACKER_UNAVAILABLE",
    "WORKFLOW_ERROR",
    "INBOX_ERROR",
    "SEAT_ERROR",
    "RpcError",
    "InvalidParams",
    "MethodNotFound",
    "UnknownHandle",
    "ProjectRootNotFound",
    "ERROR_CODES",
    "error_for",
]

# JSON-RPC 2.0 reserved codes.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# Application codes (-32000..-32099 is the implementation-defined server range).
TIK_ERROR = -32000  # any other TikError
PERMISSION_DENIED = -32001
INCREMENT_VERSION_REQUIRED = -32002
RECORD_NOT_FOUND = -32003
RECORD_NOT_READY = -32004
RECORD_EXISTS = -32005
NAME_COLLISION = -32006
INVALID_VALUE = (
    -32007
)  # InvalidName, WrongKind, ParentDeleted, SourceFileError: the request named the wrong thing
CLAIM_COLLISION = -32008
CLAIM_NOT_OWNED = -32009
POINTER_CONFLICT = -32010
STORE_BUSY = -32011  # retryable
SCHEMA_TOO_NEW = -32012
PUBLISH_ERROR = -32013
DCC_MISMATCH = -32014
UNKNOWN_HANDLE = -32020
TRACKER_ERROR = -32015  # a production tracker refused (unknown project, not linked...)
TRACKER_AUTH = -32016  # no tracker login on this machine, or the tracker refused it
TRACKER_UNAVAILABLE = -32017  # the tracker could not be reached; retryable
WORKFLOW_ERROR = -32018  # a publish workflow cannot be read or would not run; data.problems
INBOX_ERROR = -32019  # a submission cannot be validated, accepted or rejected (state, files)
SEAT_ERROR = -32021  # an external seat's gateway refused or could not be reached
STUDIO_NOT_FOUND = -32022  # the folder holds no studio (decision 0013); data.folder, data.damaged
HOOK_VETO = -32030  # a save or publish hook said no (TM5-170); data.hook, data.reason


class RpcError(Exception):
    """An error raised by the sidecar layer itself with an explicit code."""

    code = INTERNAL_ERROR

    def __init__(self, message: str, *, code: int | None = None, data: dict | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        self.data = dict(data or {})


class InvalidParams(RpcError):
    code = INVALID_PARAMS


class MethodNotFound(RpcError):
    code = METHOD_NOT_FOUND


class UnknownHandle(RpcError):
    """The project handle was never opened here, or was closed."""

    code = UNKNOWN_HANDLE


class ProjectRootNotFound(InvalidParams):
    """``project.open`` was given a path that is not an existing directory."""


#: Most specific first. Looked up along the exception's MRO.
ERROR_CODES: dict[type[BaseException], int] = {
    core.PermissionDenied: PERMISSION_DENIED,
    core.IncrementVersionRequired: INCREMENT_VERSION_REQUIRED,
    core.RecordNotFound: RECORD_NOT_FOUND,
    core.RecordNotReady: RECORD_NOT_READY,
    core.RecordExists: RECORD_EXISTS,
    engine_errors.NameCollision: NAME_COLLISION,
    engine_errors.InvalidName: INVALID_VALUE,
    engine_errors.WrongKind: INVALID_VALUE,
    engine_errors.ParentDeleted: INVALID_VALUE,
    engine_errors.SourceFileError: INVALID_VALUE,
    engine_errors.InvalidMetadata: INVALID_VALUE,
    engine_errors.NotConflicted: INVALID_VALUE,
    engine_errors.InvalidTemplate: INVALID_VALUE,
    engine_errors.BatchRefused: INVALID_VALUE,
    engine_errors.NotesRequired: INVALID_VALUE,
    InvalidSetting: INVALID_VALUE,
    core.ClaimCollision: CLAIM_COLLISION,
    core.ClaimNotOwned: CLAIM_NOT_OWNED,
    core.PointerConflict: POINTER_CONFLICT,
    core.StoreBusy: STORE_BUSY,
    core.SchemaTooNew: SCHEMA_TOO_NEW,
    engine_errors.PublishError: PUBLISH_ERROR,
    engine_errors.DccMismatch: DCC_MISMATCH,
    trackers.TrackerAuthError: TRACKER_AUTH,
    trackers.TrackerUnavailable: TRACKER_UNAVAILABLE,
    trackers.TrackerError: TRACKER_ERROR,
    WorkflowConflict: WORKFLOW_ERROR,
    WorkflowError: WORKFLOW_ERROR,
    SubmissionError: INBOX_ERROR,
    seats.SeatError: SEAT_ERROR,
    engine_errors.StudioNotFound: STUDIO_NOT_FOUND,
    Veto: HOOK_VETO,
    core.TikError: TIK_ERROR,
    # Engine validation (bad field name, bad annotation value) raises ValueError.
    ValueError: INVALID_PARAMS,
}

_EXTRA_ATTRS = (
    "reason",
    "hook",
    "stream_id",
    "number",
    "name",
    "existing",
    "existing_id",
    "expected",
    "folder",
    "record_id",
    "tracker",
)


def error_for(exc: BaseException) -> dict[str, Any] | None:
    """The JSON-RPC error object for a known exception, or ``None`` if it is unexpected."""
    if isinstance(exc, RpcError):
        data = {"type": type(exc).__name__, **exc.data}
        return {"code": exc.code, "message": str(exc), "data": data}
    for cls in type(exc).__mro__:
        code = ERROR_CODES.get(cls)
        if code is None:
            continue
        data: dict[str, Any] = {"type": type(exc).__name__}
        for attr in _EXTRA_ATTRS:
            value = getattr(exc, attr, None)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                data[attr] = value
        if isinstance(exc, seats.SeatError) and exc.code:
            data["code"] = exc.code
        if isinstance(exc, WorkflowError):
            data["problems"] = [p.to_dict() for p in exc.problems]
            if exc.users is not None:
                data["users"] = exc.users
        if isinstance(exc, WorkflowConflict):
            data["conflict"] = True
            data["hash"] = exc.hash
        if isinstance(exc, engine_errors.BatchRefused):
            data["problems"] = [{"record_id": i, "message": why} for i, why in exc.problems]
        if isinstance(exc, engine_errors.StudioNotFound):
            data["damaged"] = exc.damaged
        if isinstance(exc, core.PointerConflict):
            data["actual"] = exc.actual
        if isinstance(exc, (core.StoreBusy, trackers.TrackerUnavailable)):
            data["retryable"] = True
        message = str(exc) or type(exc).__name__
        if isinstance(exc, core.RecordNotFound):
            message = f"record not found: {message}"
        elif isinstance(exc, core.RecordNotReady):
            message = f"record not written completely yet: {message}"
        return {"code": code, "message": message, "data": data}
    return None
