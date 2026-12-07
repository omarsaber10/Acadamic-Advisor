"""One-time, payload-bound approval grants.

The ONLY code that may grant an approval is the graph's human-review step, and only after the student has
answered an explicit confirmation turn.  Every write service (register / edit / remove registration, submit an
exception request) calls `consume()` first, so a write without a matching, unexpired, unused approval for the
SAME payload the student was shown raises ApprovalError and changes nothing.

Prototype note: grants live in process memory.  A production system needs durable, signed approvals tied to an
authenticated session.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid

from . import config


class ApprovalError(PermissionError):
    pass


_LOCK = threading.Lock()
_GRANTS: dict[str, dict] = {}


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def grant(student_id: int, action_type: str, payload: dict, ttl: int | None = None) -> str:
    approval_id = uuid.uuid4().hex
    with _LOCK:
        _GRANTS[approval_id] = {
            "student_id": int(student_id), "action_type": action_type, "hash": payload_hash(payload),
            "expires": time.time() + (ttl if ttl is not None else config.APPROVAL_TTL_SECONDS),
        }
    return approval_id


def consume(approval_id: str | None, student_id: int, action_type: str, payload: dict) -> None:
    """Validate and burn the grant. Raises ApprovalError for anything that does not match exactly."""
    if not approval_id:
        raise ApprovalError("No student approval was supplied; nothing was written.")
    with _LOCK:
        g = _GRANTS.pop(approval_id, None)
    if g is None:
        raise ApprovalError("Approval not found or already used; nothing was written.")
    if g["expires"] < time.time():
        raise ApprovalError("Approval expired; ask the student to confirm again.")
    if g["student_id"] != int(student_id) or g["action_type"] != action_type:
        raise ApprovalError("Approval was issued for a different student or action.")
    if g["hash"] != payload_hash(payload):
        raise ApprovalError("The data to write differs from what the student approved.")


def clear() -> None:
    with _LOCK:
        _GRANTS.clear()
