"""Replacing thumbnails (TM5-151): a new image beside the original, named by a write-once
annotation, for work versions and publish versions, with the history kept."""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.core import records
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy, actor_for
from tik_manager5.engine.protect import writable_files
from tik_manager5.engine.purge import plan, purge
from tik_manager5.engine.thumbnails import current_thumbnail

from .conftest import ANIL, ARDA, FakeSceneHandler
from .test_publishing import _extract


def _image(tmp_path, name="grab.png", data=b"\x89PNG new"):
    path = tmp_path / "incoming" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


def test_a_replacement_sits_beside_the_original(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    original = version.body["thumbnail"]
    first = engine.replace_thumbnail(version.id, _image(tmp_path), "screen")
    value = first.body["value"]
    assert value["source"] == "screen" and value["size"] == 8 and len(value["sha256"]) == 64
    new = tmp_path / value["path"]
    assert new.parent == (tmp_path / original).parent and new.suffix == ".png"
    assert new.name.startswith("anim_Animation_main_v001_thumbnail_")
    assert (tmp_path / original).read_bytes() == b"jpg"  # never written over
    assert current_thumbnail(engine.index, engine.index.get(version.id)) == value["path"]

    second = engine.replace_thumbnail(version.id, _image(tmp_path, "view.jpg"), "viewport")
    history = engine.thumbnail_history(version.id)
    assert [h["source"] for h in history] == ["viewport", "screen", "saved"]
    assert history[0]["path"] == second.body["value"]["path"] and history[0]["current"]
    assert history[-1] == {
        "path": original,
        "by": "arda",
        "at": version.created_at,
        "source": "saved",
        "annotation_id": None,
        "current": False,
    }


def test_publish_versions_take_one_in_their_package(engine, shot, handler, tmp_path):
    v1 = engine.new_work_version(shot["work"].id, handler)
    publish_version = engine.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    done = engine.replace_thumbnail(publish_version.id, _image(tmp_path, "anim.gif"), "file")
    path = done.body["value"]["path"]
    package = engine.publishing.package_dir(publish_version)
    assert (tmp_path / path).parent == package and path.endswith(".gif")
    assert current_thumbnail(engine.index, engine.index.get(publish_version.id)) == path


@pytest.mark.parametrize("write_protect", [True, False])
def test_a_publish_versions_new_thumbnail_is_read_only_as_its_package(
    engine, shot, handler, tmp_path, write_protect
):
    engine.set_setting("publish", "write_protect", write_protect)
    v1 = engine.new_work_version(shot["work"].id, handler)
    publish_version = engine.publish(v1.id, _extract({"main": ("a.abc", b"x")}), "main")
    done = engine.replace_thumbnail(publish_version.id, _image(tmp_path), "file")
    package = engine.publishing.package_dir(publish_version)
    target = engine.ctx.abs_path(done.body["value"]["path"])
    # Nothing in a protected package is writable again (``tik verify``'s check).
    if write_protect:
        assert writable_files(package) == []
    else:
        assert target in writable_files(package)


def test_what_is_refused(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    with pytest.raises(ValueError, match="is a .jpg, .jpeg, .png, .gif, .webp image"):
        engine.replace_thumbnail(version.id, _image(tmp_path, "notes.txt"))
    with pytest.raises(ValueError, match="source must be one of"):
        engine.replace_thumbnail(version.id, _image(tmp_path), "camera")
    with pytest.raises(ValueError, match="only work versions and publish versions"):
        engine.replace_thumbnail(shot["work"].id, _image(tmp_path))
    with pytest.raises(FileNotFoundError):
        engine.replace_thumbnail(version.id, tmp_path / "gone.png")
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.projects.annotate(engine.principal, version.id, "thumbnail", {"path": "x"})


def test_the_author_or_a_reviewer_replaces_it(make_engine, shot, tmp_path):
    admin = make_engine()
    project = shot["project"]
    grant(admin, project.id, ANIL.id, project.id, ["write_work_versions"])
    anil = make_engine(ANIL, policy=GrantPolicy(admin.store))
    mine = anil.new_work_version(shot["work"].id, FakeSceneHandler())
    anil.replace_thumbnail(mine.id, _image(tmp_path))
    theirs = admin.new_work_version(shot["work"].id, FakeSceneHandler())
    anil.refresh()
    with pytest.raises(PermissionDenied, match="review"):
        anil.replace_thumbnail(theirs.id, _image(tmp_path))
    grant(admin, project.id, ANIL.id, project.id, ["review"])
    anil.replace_thumbnail(theirs.id, _image(tmp_path))


def test_a_purge_takes_the_replaced_thumbnails_too(engine, shot, handler, tmp_path):
    version = engine.new_work_version(shot["work"].id, handler)
    path = engine.replace_thumbnail(version.id, _image(tmp_path)).body["value"]["path"]
    engine.delete_version(version.id)
    (item,) = plan(engine)
    assert path in [f.path for f in item.files]
    purge(engine, [item.record_id])
    assert not (tmp_path / path).exists()


def test_the_history_is_never_ordered_by_the_clock(
    engine, make_engine, shot, handler, tmp_path, monkeypatch
):
    version = engine.new_work_version(shot["work"].id, handler)
    first = engine.replace_thumbnail(version.id, _image(tmp_path), "screen")
    other = make_engine(ARDA, actor=actor_for(ARDA, "other-pc"))
    monkeypatch.setattr(records, "utc_now", lambda: "2000-01-01T00:00:00Z")  # clock behind
    second = other.replace_thumbnail(version.id, _image(tmp_path, "view.jpg"), "viewport")
    monkeypatch.undo()
    assert second.created_at < first.created_at
    engine.refresh()
    history = engine.thumbnail_history(version.id)
    assert [h["annotation_id"] for h in history] == [second.id, first.id, None]
    assert history[0]["current"] and not history[1]["current"]
