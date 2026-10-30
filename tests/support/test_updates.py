"""The opt-in update check (TM5-162): no network unless it is on."""

from __future__ import annotations

import hashlib
import http.client
import json
import urllib.request

import pytest

from tik_manager5.support import updates

GITHUB = [
    {
        "tag_name": "v5.2.0b1",
        "prerelease": True,
        "html_url": "https://example.test/5.2.0b1",
        "assets": [],
    },
    {
        "tag_name": "v5.1.2",
        "prerelease": False,
        "html_url": "https://example.test/5.1.2",
        "body": "Fixes",
        "assets": [
            {
                "name": "TikManager5-5.1.2-win-x64-setup.exe",
                "browser_download_url": "https://dl.test/i.exe",
            },
            {
                "name": "TikManager5-5.1.2-win-x64-setup.exe.sha256",
                "browser_download_url": "https://dl.test/i.exe.sha256",
            },
        ],
    },
    {"tag_name": "v5.0.0", "prerelease": False, "assets": []},
    {"tag_name": "nightly", "assets": []},
    {"tag_name": "v9.0.0", "draft": True},
]


def _fetcher(pages):
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        value = pages[url]
        if isinstance(value, Exception):
            raise value
        return value if isinstance(value, bytes) else json.dumps(value).encode()

    fetch.calls = calls
    return fetch


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the network was used")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def test_off_by_default_makes_no_call(no_network):
    fetch = _fetcher({})
    for config in ({}, {"check": False, "feed": "https://feed.test", "pinned": "5.1.2"}):
        result = updates.check(config, "5.0.0", fetch=fetch)
        assert result["status"] == "off" and "Settings > Updates" in result["message"]
        assert updates.check(config, "5.0.0")["status"] == "off"  # the real fetch
    assert fetch.calls == []
    with pytest.raises(updates.UpdateError, match="off"):
        updates.download({}, {"installer": "https://dl.test/i.exe"}, "/nowhere", fetch=fetch)
    assert fetch.calls == []


def test_versions_sort_like_releases():
    order = ["5.0.0.dev0", "5.0.0a1", "5.0.0b2", "5.0.0rc1", "5.0.0", "5.0.1", "v5.1", "5.10.0"]
    keys = [updates.parse_version(v) for v in order]
    assert keys == sorted(keys)
    assert updates.parse_version("nightly") is None
    assert updates.is_newer("5.1.2", "5.0.0.dev0") and not updates.is_newer("5.0.0", "5.0.0")


def test_stable_channel_skips_prereleases_and_beta_takes_them(monkeypatch):
    monkeypatch.setattr(updates, "_platform_tag", lambda: "win-x64")
    fetch = _fetcher({updates.DEFAULT_FEED: GITHUB})
    stable = updates.check({"check": True}, "5.0.0", fetch=fetch)
    assert stable["status"] == "newer" and stable["release"]["version"] == "5.1.2"
    assert stable["release"]["installer"] == "https://dl.test/i.exe"
    assert stable["release"]["sha256_url"] == "https://dl.test/i.exe.sha256"
    assert stable["approved"] is False
    beta = updates.check({"check": True, "channel": "beta"}, "5.0.0", fetch=fetch)
    assert beta["release"]["version"] == "5.2.0b1"
    same = updates.check({"check": True}, "5.1.2", fetch=fetch)
    assert same["status"] == "current"


#: What package.yml attaches to a release: every platform's files and the server archives.
RELEASE_ASSETS = [
    "TikManager5-5.1.2-osx-arm64.dmg",
    "TikManager5-5.1.2-osx-x64.dmg",
    "TikManager5-5.1.2-win-x64-setup.exe",
    "tik-manager5-5.1.2-linux-x64.tar.gz",
    "tik-manager5-server-5.1.2-linux-x64.tar.gz",
    "tik-manager5-server-5.1.2-win-x64.zip",
]


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("win32", "AMD64", "TikManager5-5.1.2-win-x64-setup.exe"),
        ("darwin", "arm64", "TikManager5-5.1.2-osx-arm64.dmg"),
        ("darwin", "x86_64", "TikManager5-5.1.2-osx-x64.dmg"),
        ("linux", "x86_64", "tik-manager5-5.1.2-linux-x64.tar.gz"),
        ("linux", "aarch64", ""),
    ],
)
def test_a_github_release_offers_this_platforms_installer(system, machine, expected):
    names = [n for a in RELEASE_ASSETS for n in (a, f"{a}.sha256")]
    release = {
        "tag_name": "v5.1.2",
        "assets": [{"name": n, "browser_download_url": f"https://dl.test/{n}"} for n in names],
    }
    tag = updates._platform_tag(system, machine)
    (row,), _ = updates.releases_from([release], platform_tag=tag or "")
    if expected:
        assert row["installer"] == f"https://dl.test/{expected}"
        assert row["sha256_url"] == f"https://dl.test/{expected}.sha256"
    else:  # no installer is built for it: only the release page is offered
        assert row["installer"] == "" and row["sha256_url"] == ""


def test_the_studio_approves_one_version(tmp_path):
    feed = tmp_path / "feed.json"
    feed.write_text(
        json.dumps(
            {
                "approved": "5.1.2",
                "releases": [
                    {"version": "5.3.0", "installer": "x"},
                    {"version": "5.1.2", "installer": "https://dl.test/a.exe", "sha256": "AB"},
                ],
            }
        )
    )
    fetch = _fetcher({})
    result = updates.check({"check": True, "feed": str(feed)}, "5.0.0", fetch=fetch)
    assert result["status"] == "newer" and result["approved"] is True
    assert result["release"]["version"] == "5.1.2" and result["release"]["sha256"] == "ab"
    assert "Your studio approved 5.1.2" in result["message"]
    assert fetch.calls == []  # a feed file needs no network
    pinned = updates.check({"check": True, "feed": str(feed), "pinned": "5.3.0"}, "5.3.0")
    assert pinned["status"] == "current" and pinned["approved"]


def test_offline_and_broken_feeds_are_a_status_not_an_exception():
    import urllib.error

    url = "https://feed.test/x.json"
    down = _fetcher({url: urllib.error.URLError("Name or service not known")})
    result = updates.check({"check": True, "feed": url}, "5.0.0", fetch=down)
    assert result["status"] == "offline" and "Name or service" in result["message"]
    slow = _fetcher({url: TimeoutError("timed out")})
    assert updates.check({"check": True, "feed": url}, "5.0.0", fetch=slow)["status"] == "offline"
    junk = _fetcher({url: b"<html>"})
    assert updates.check({"check": True, "feed": url}, "5.0.0", fetch=junk)["status"] == "error"
    missing = {"check": True, "feed": "/no/such/feed.json"}
    assert updates.check(missing, "5.0.0")["status"] == "offline"
    for error in (http.client.IncompleteRead(b"x", 10), http.client.BadStatusLine("x")):
        cut = _fetcher({url: error})
        assert updates.check({"check": True, "feed": url}, "5.0.0", fetch=cut)["status"] == (
            "offline"
        )
    bad_port = {"check": True, "feed": "http://127.0.0.1:80a/feed.json"}
    assert updates.check(bad_port, "5.0.0")["status"] == "offline"  # InvalidURL, no connection


def test_a_truncated_download_is_an_update_error(tmp_path):
    config = {"check": True}
    cut = _fetcher({"https://dl.test/i.exe": http.client.IncompleteRead(b"x", 10)})
    with pytest.raises(updates.UpdateError, match="download"):
        updates.download(
            config, {"installer": "https://dl.test/i.exe", "sha256": "a" * 64}, tmp_path, fetch=cut
        )
    bad = _fetcher({"https://dl.test/i.exe.sha256": http.client.BadStatusLine("x")})
    release = {"installer": "https://dl.test/i.exe", "sha256_url": "https://dl.test/i.exe.sha256"}
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.download(config, release, tmp_path, fetch=bad)
    assert list(tmp_path.iterdir()) == []


def test_download_keeps_only_an_installer_whose_sha256_matches(tmp_path):
    data = b"installer bytes"
    digest = hashlib.sha256(data).hexdigest()
    release = {"installer": "https://dl.test/i.exe", "sha256_url": "https://dl.test/i.exe.sha256"}
    good = _fetcher(
        {
            "https://dl.test/i.exe": data,
            "https://dl.test/i.exe.sha256": f"{digest}  i.exe\n".encode(),
        }
    )
    path = updates.download({"check": True}, release, tmp_path, fetch=good)
    assert path == tmp_path / "i.exe" and updates.sha256_of(path) == digest
    path.unlink()
    bad = _fetcher(
        {"https://dl.test/i.exe": b"tampered", "https://dl.test/i.exe.sha256": digest.encode()}
    )
    with pytest.raises(updates.UpdateError, match="was not kept"):
        updates.download({"check": True}, release, tmp_path, fetch=bad)
    assert not (tmp_path / "i.exe").exists()
    with pytest.raises(updates.UpdateError, match="no SHA-256"):
        updates.download(
            {"check": True}, {"installer": "https://dl.test/i.exe"}, tmp_path, fetch=good
        )
    with pytest.raises(updates.UpdateError, match="no installer"):
        updates.download({"check": True}, {"version": "5.1.2"}, tmp_path, fetch=good)


def test_an_installer_on_a_windows_share_is_downloaded_into_the_folder(tmp_path, monkeypatch):
    """A drive or UNC path names the file only by backslashes; the download still goes into
    the folder, never back over the studio's own installer."""
    data = b"installer bytes"
    release = {
        "installer": r"\\nas\tik\releases\TikManager5-5.1.2.exe",
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    monkeypatch.setattr(updates, "_read_file_or_url", lambda url, fetch, timeout: data)
    path = updates.download({"check": True}, release, tmp_path / "dl")
    assert path == tmp_path / "dl" / "TikManager5-5.1.2.exe" and path.read_bytes() == data
    assert updates._installer_name(r"S:\tik\TikManager5-5.1.2.exe") == "TikManager5-5.1.2.exe"
    assert updates._installer_name("https://dl.test/a.exe?sig=1") == "a.exe"
    assert updates._installer_name("S:x.exe") == updates._installer_name("..") == "installer"
    (tmp_path / "taken").write_text("a file, not a folder")
    with pytest.raises(updates.UpdateError, match="Could not save"):
        updates.download({"check": True}, release, tmp_path / "taken")


def test_a_studio_feed_reads_the_installers_sha256_file_from_disk(tmp_path):
    """A studio feed may put each installer's ``.sha256`` beside it in the studio folder;
    that path is read from disk, never handed to urllib."""
    data = b"installer bytes"
    (tmp_path / "i.exe").write_bytes(data)
    (tmp_path / "i.exe.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  i.exe\n")
    release = {"installer": str(tmp_path / "i.exe"), "sha256_url": str(tmp_path / "i.exe.sha256")}
    fetch = _fetcher({})
    path = updates.download({"check": True}, release, tmp_path / "out", fetch=fetch)
    assert path == tmp_path / "out" / "i.exe" and path.read_bytes() == data
    assert fetch.calls == []
    gone = dict(release, sha256_url=str(tmp_path / "missing.sha256"))
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.download({"check": True}, gone, tmp_path / "out2", fetch=fetch)

    def malformed(url, timeout):
        raise ValueError(f"unknown url type: {url!r}")

    odd = {"installer": "https://dl.test/i.exe", "sha256_url": "https://dl.test/i.exe.sha256"}
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.download({"check": True}, odd, tmp_path / "out3", fetch=malformed)
    given = {"installer": "https://dl.test/i.exe", "sha256": "a" * 64}
    with pytest.raises(updates.UpdateError, match="download"):
        updates.download({"check": True}, given, tmp_path / "out4", fetch=malformed)


@pytest.mark.parametrize(
    "feed",
    [
        {"releases": 3},
        {"releases": {"a": 1}},
        [{"tag_name": "5.1.0", "assets": 5}],
    ],
)
def test_a_feed_in_the_wrong_shape_is_a_status_not_an_exception(tmp_path, feed):
    path = tmp_path / "feed.json"
    path.write_text(json.dumps(feed))
    result = updates.check({"check": True, "feed": str(path)}, "5.0.0")
    assert result["status"] in ("error", "current", "newer")
    rows, _ = updates.releases_from(feed, platform_tag="win-x64")
    assert all(row["installer"] == "" for row in rows)
