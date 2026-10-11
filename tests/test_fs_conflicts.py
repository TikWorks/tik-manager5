import pytest

from tik_manager5.store.fs.conflicts import ClaimFileName, claim_filename, parse_claim_filename


def test_canonical_name():
    assert claim_filename(6) == "v00006.claim"
    assert claim_filename(123456) == "v123456.claim"
    assert parse_claim_filename("v00006.claim") == ClaimFileName(6)
    assert parse_claim_filename("v123456.claim") == ClaimFileName(123456)
    with pytest.raises(ValueError):
        claim_filename(0)


@pytest.mark.parametrize(
    "name",
    [
        "v00006 (Arda's conflicted copy 2026-09-25).claim",
        "v00006 (conflicted copy 2026-09-25).claim",
        "v00006 (Arda's conflicted copy 2026-09-25 (1)).claim",
        "v00006 (WS-01's Conflicted Copy 2026-09-25).claim",
    ],
)
def test_dropbox(name):
    assert parse_claim_filename(name) == ClaimFileName(6, True, "dropbox")


def test_nextcloud_style_is_read_as_dropbox_pattern():
    parsed = parse_claim_filename("v00006 (conflicted copy 2026-09-25 101512).claim")
    assert parsed is not None and parsed.number == 6 and parsed.conflicted


@pytest.mark.parametrize("name", ["v00006 (1).claim", "v00006 (12).claim"])
def test_google_drive(name):
    assert parse_claim_filename(name) == ClaimFileName(6, True, "gdrive")


@pytest.mark.parametrize(
    "name", ["v00006-WS-ARDA.claim", "v00006-DESKTOP-4F2K9.claim", "v00006-ws01-2.claim"]
)
def test_onedrive(name):
    assert parse_claim_filename(name) == ClaimFileName(6, True, "onedrive")


def test_syncthing():
    parsed = parse_claim_filename("v00006.sync-conflict-20260925-101512-ABCDEFG.claim")
    assert parsed == ClaimFileName(6, True, "syncthing")


def test_unknown_parenthesised_label_is_still_a_conflict():
    assert parse_claim_filename("v00006 (Konfliktkopie von Arda).claim") == ClaimFileName(
        6, True, "unknown"
    )


@pytest.mark.parametrize(
    "name",
    [
        ".v00006.claim.1a2b3c.tmp",
        ".v00006.claim",
        "v00006.claim.tmp",
        "v00006.json",
        "notes.txt",
        "vABC.claim",
        "desktop.ini",
    ],
)
def test_not_claims(name):
    assert parse_claim_filename(name) is None
