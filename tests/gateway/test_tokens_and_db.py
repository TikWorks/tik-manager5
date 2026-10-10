"""Access tokens, invitations, sessions and the append-only audit log."""

from __future__ import annotations

import sqlite3
import time

import pytest

from tik_gateway import tokens
from tik_gateway.db import GatewayDb


def _claims(**kwargs) -> tokens.AccessClaims:
    now = time.time()
    values = dict(
        seat_id="seat",
        project_id="proj",
        session_id="sess",
        assignments=("a1",),
        issued_at=now,
        expires_at=now + 60,
    )
    values.update(kwargs)
    return tokens.AccessClaims(**values)


def test_a_token_verifies_with_its_key_only():
    key = tokens.new_secret()
    token = tokens.mint(key, _claims())
    claims = tokens.verify(key, token, time.time())
    assert claims.seat_id == "seat" and claims.assignments == ("a1",)
    assert tokens.peek_project(token) == "proj"
    with pytest.raises(tokens.TokenError) as err:
        tokens.verify(tokens.new_secret(), token, time.time())
    assert err.value.code == "unauthorized"


def test_a_tampered_or_damaged_token_is_refused():
    key = tokens.new_secret()
    prefix, body, sig = tokens.mint(key, _claims()).split(".")
    other = tokens.mint(key, _claims(seat_id="someone-else")).split(".")[1]
    for bad in (f"{prefix}.{other}.{sig}", "tik1.x", "nonsense", f"tik2.{body}.{sig}"):
        with pytest.raises(tokens.TokenError):
            tokens.verify(key, bad, time.time())
    assert tokens.peek_project("tik1.!!!.x") is None


def test_an_expired_token_says_so():
    key = tokens.new_secret()
    token = tokens.mint(key, _claims(expires_at=time.time() - 1))
    with pytest.raises(tokens.TokenError) as err:
        tokens.verify(key, token, time.time())
    assert err.value.code == "expired"


def test_invitations_are_single_use_and_expire(tmp_path):
    db = GatewayDb(tmp_path / "g.sqlite3")
    db.add_seat("seat-1", "proj", "Jane")
    token = db.create_invitation("seat-1", 60)
    assert db.use_invitation("wrong") is None
    assert db.use_invitation(token) == "seat-1"
    assert db.use_invitation(token) is None  # used
    old = db.create_invitation("seat-1", -1)
    assert db.use_invitation(old) is None  # expired
    revoked = db.create_invitation("seat-1", 60)
    db.revoke_seat("seat-1", "arda", "job done")
    assert db.use_invitation(revoked) is None
    assert db.seat("seat-1").revoke_reason == "job done"
    assert db.revoke_seat("seat-1") is False
    db.close()


def test_only_hashes_of_secrets_are_stored(tmp_path):
    path = tmp_path / "g.sqlite3"
    db = GatewayDb(path)
    db.add_seat("seat-1", "proj", "Jane")
    invitation = db.create_invitation("seat-1", 60)
    refresh = db.create_session("sess-1", "seat-1", 60)
    db.close()
    raw = b"".join(p.read_bytes() for p in tmp_path.iterdir() if p.is_file())
    assert invitation.encode() not in raw and refresh.encode() not in raw


def test_the_audit_log_is_append_only(tmp_path):
    db = GatewayDb(tmp_path / "g.sqlite3")
    seq = db.audit(method="GET", path="/v1/view", status=200, outcome="ok", seat_id="s")
    db.audit(method="GET", path="/v1/records/x", status=403, outcome="forbidden", seat_id="s")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db._conn.execute("UPDATE audit SET status = 200 WHERE seq = ?", (seq,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db._conn.execute("DELETE FROM audit")
    rows = db.audit_rows(seat_id="s")
    assert [r["status"] for r in rows] == [200, 403]
    assert db.audit_rows(after=seq)[0]["status"] == 403
    db.close()
