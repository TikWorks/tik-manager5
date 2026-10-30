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


def test_a_token_with_non_ascii_text_is_refused_not_a_crash():
    """Headers arrive decoded as latin-1, so a token can hold any of those characters."""
    key = tokens.new_secret()
    head = tokens.mint(key, _claims()).rsplit(".", 1)[0]
    for bad in (f"{head}.\xe9", f"{head}\xe9.sig", "tik1.\xe9.sig"):
        with pytest.raises(tokens.TokenError) as err:
            tokens.verify(key, bad, time.time())
        assert err.value.code == "unauthorized"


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
    assert db.invitation_seat("wrong") is None
    assert db.invitation_seat(token) == "seat-1"  # a look leaves it unused
    assert db.use_invitation(token) == "seat-1"
    assert db.invitation_seat(token) is None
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


def test_gateway_and_relay_avoid_zip_strict():
    """``zip(strict=)`` is Python 3.10+; on 3.9 it raised after ``invite`` had written the
    seat (the invitation was never printed) and on every audit export."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    found = []
    for folder in ("gateway", "relay"):
        for path in sorted((root / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "zip"
                    and any(k.arg == "strict" for k in node.keywords)
                ):
                    found.append(f"{path.relative_to(root)}:{node.lineno}")
    assert found == [], "use tik_manager5.core.iters.zip_equal"


def test_rotating_a_key_refuses_tokens_minted_before(tmp_path):
    db = GatewayDb(tmp_path / "g.sqlite3")
    old = db.add_project("proj", str(tmp_path), str(tmp_path)).token_key
    token = tokens.mint(old, _claims())
    db.rotate_key("proj")
    new = db.project("proj").token_key
    assert new != old
    with pytest.raises(tokens.TokenError):
        tokens.verify(new, token, time.time())
    assert db.add_project("proj", str(tmp_path), str(tmp_path)).token_key == new  # kept
    db.close()
