"""The studio's inbox: external seats' submissions, held until validated and accepted.

A seat's publish becomes a submission (``tik_manager5.inbox.submissions``): a write-once record and
its files, quarantined in ``<metadata root>/inbox/``. A studio machine validates it with the
project's publish workflow (``tik_manager5.inbox.validation``), then accepts it into a publish
version through the normal publish path, or rejects it with a reason. See
``docs/decisions/0007-gateway-and-external-seats.md``.
"""

from tik_manager5.inbox.submissions import (
    FINAL_STATES,
    INBOX_DIR,
    IngestState,
    Submission,
    SubmissionError,
    SubmittedFile,
    accept,
    find_submission,
    get_submission,
    inbox_root,
    list_submissions,
    reject,
    submission_dir,
    submit,
)
from tik_manager5.inbox.validation import SubmissionHost, SubmittedScene, ValidationReport, validate

__all__ = [
    "FINAL_STATES",
    "INBOX_DIR",
    "IngestState",
    "Submission",
    "SubmissionError",
    "SubmittedFile",
    "accept",
    "find_submission",
    "get_submission",
    "inbox_root",
    "list_submissions",
    "reject",
    "submission_dir",
    "submit",
    "SubmissionHost",
    "SubmittedScene",
    "ValidationReport",
    "validate",
]
