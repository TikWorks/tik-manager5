import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.settings import field_for
from tik_manager5.engine import AllowAllPolicy, GrantPolicy, Principal, authorize
from tik_manager5.engine.auth import capability_for
from tik_manager5.engine.grants import Grants, Rights

from .conftest import FakeSceneHandler

ADMIN = Principal("admin", "Admin", "user")
ARTIST = Principal("artist", "Artist", "user")
VENDOR = Principal("vendor", "Vendor", "external")
BOT = Principal("bot", "Render bot", "service")


@pytest.fixture
def tree(make_engine):
    """Built by an unrestricted admin, then policed by GrantPolicy."""
    admin = make_engine(ADMIN)
    project = admin.create_project("Demo")
    seq = admin.create_subproject(project.id, "SEQ01", "sequence")
    sh10 = admin.create_subproject(seq.id, "SH010", "shot")
    sh20 = admin.create_subproject(seq.id, "SH020", "shot")
    t10 = admin.create_task(sh10.id, "anim", ["Animation"])
    t20 = admin.create_task(sh20.id, "anim", ["Animation"])
    (c10,) = admin.children(t10.id, "category")
    (c20,) = admin.children(t20.id, "category")
    w10 = admin.create_work(c10.id, "main", "maya")
    w20 = admin.create_work(c20.id, "main", "maya")
    return {
        "admin": admin,
        "project": project,
        "seq": seq,
        "sh10": sh10,
        "sh20": sh20,
        "t10": t10,
        "w10": w10,
        "w20": w20,
    }


def test_principal_validation():
    with pytest.raises(ValueError):
        Principal("")
    with pytest.raises(ValueError):
        Principal("x", type="robot")
    assert Principal("x").display_name == "x"


def test_capability_mapping():
    assert capability_for("new_work_version") == "write_work_versions"
    assert capability_for("create_category") == "create_structure"
    assert capability_for("publish") == "publish"
    assert capability_for("promote_publish_version") == "promote"
    assert capability_for("annotate.status") == "review"
    assert capability_for("read_files") == "read_files"
    with pytest.raises(ValueError):
        capability_for("fly")


def test_allow_all_policy():
    authorize(VENDOR, "configure", None, AllowAllPolicy())


def test_grant_subtree_scoping(tree):
    admin = tree["admin"]
    grant(admin, tree["project"].id, ARTIST.id, tree["sh10"].id, ["write_work_versions"])
    policy = GrantPolicy(admin.store)
    authorize(ARTIST, "new_work_version", tree["w10"].id, policy)  # below the scope
    authorize(ARTIST, "new_work_version", tree["sh10"].id, policy)  # the scope itself
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "new_work_version", tree["w20"].id, policy)  # sibling subtree
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "new_work_version", tree["seq"].id, policy)  # above the scope
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "publish", tree["w10"].id, policy)  # capability not granted


def test_members_default_read_only(tree):
    policy = GrantPolicy(tree["admin"].store)
    authorize(ARTIST, "read", tree["w20"].id, policy)
    authorize(BOT, "open_work_version", tree["w20"].id, policy)
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "new_work_version", tree["w20"].id, policy)
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "create_project", None, policy)
    strict = GrantPolicy(tree["admin"].store, member_defaults=())
    with pytest.raises(PermissionDenied):
        authorize(ARTIST, "read", tree["w20"].id, strict)


def test_external_default_deny(tree):
    admin = tree["admin"]
    policy = GrantPolicy(admin.store)
    for action in ("read", "open_work_version", "new_work_version", "publish", "configure"):
        with pytest.raises(PermissionDenied):
            authorize(VENDOR, action, tree["w10"].id, policy)
    grant(admin, tree["project"].id, VENDOR.id, tree["sh20"].id, ["read_meta", "review"])
    authorize(VENDOR, "read", tree["w20"].id, policy)  # policy refreshes and sees the grant
    authorize(VENDOR, "annotate.status", tree["w20"].id, policy)
    with pytest.raises(PermissionDenied):
        authorize(VENDOR, "read", tree["w10"].id, policy)
    with pytest.raises(PermissionDenied):
        authorize(VENDOR, "read_files", tree["w20"].id, policy)


def test_unknown_target_denied(tree):
    policy = GrantPolicy(tree["admin"].store)
    grant(tree["admin"], tree["project"].id, VENDOR.id, tree["project"].id, ["read_meta"])
    with pytest.raises(PermissionDenied):
        authorize(VENDOR, "read", "01890000-0000-7000-8000-000000000000", policy)


def test_revoked_grant(tree):
    admin = tree["admin"]
    revoked = grant(admin, tree["project"].id, VENDOR.id, tree["sh10"].id, ["read_meta"])
    policy = GrantPolicy(admin.store)
    authorize(VENDOR, "read", tree["w10"].id, policy)
    admin.annotate(revoked.id, "deleted", True)
    with pytest.raises(PermissionDenied):
        authorize(VENDOR, "read", tree["w10"].id, policy)


def test_grants_are_per_principal(tree):
    admin = tree["admin"]
    grant(admin, tree["project"].id, ARTIST.id, tree["project"].id, ["publish"])
    policy = GrantPolicy(admin.store)
    authorize(ARTIST, "publish", tree["w20"].id, policy)
    with pytest.raises(PermissionDenied):
        authorize(BOT, "publish", tree["w20"].id, policy)


def test_engine_enforces_grant_policy(tree, make_engine):
    admin = tree["admin"]
    grant(admin, tree["project"].id, ARTIST.id, tree["sh10"].id, ["write_work_versions"])
    policy = GrantPolicy(admin.store)
    artist = make_engine(ARTIST, policy=policy)
    v = artist.new_work_version(tree["w10"].id, FakeSceneHandler())
    assert v.body["author"] == ARTIST.id
    with pytest.raises(PermissionDenied):
        artist.new_work_version(tree["w20"].id, FakeSceneHandler())
    with pytest.raises(PermissionDenied):
        artist.publish(v.id, [], "main")
    with pytest.raises(PermissionDenied):
        artist.create_subproject(tree["sh10"].id, "x", "asset")
    with pytest.raises(PermissionDenied):
        artist.create_category(tree["t10"].id, "Layout")
    assert artist.store.list_claims(tree["w20"].id) == []

    vendor = make_engine(VENDOR, policy=policy)
    with pytest.raises(PermissionDenied):
        vendor.children(tree["project"].id)
    with pytest.raises(PermissionDenied):
        vendor.open_work_version(v.id)


def test_a_role_grant_gives_its_role(tree):
    admin, project = tree["admin"], tree["project"]
    policy = GrantPolicy(admin.store)
    Grants(engine=admin).set_role(ARTIST.id, "lead")
    assert policy.allows(ARTIST, "create_structure", tree["w20"].id)
    assert not policy.allows(ARTIST, "delete_nonempty", tree["w20"].id)
    # The project's roles section changes a preset for its grants.
    lead = {"label": "Lead", "capabilities": ["create_structure", "promote"]}
    admin.annotate(project.id, field_for("roles", "lead"), lead)
    assert policy.allows(ARTIST, "promote", tree["w20"].id)
    Grants(engine=admin).set_role(ARTIST.id, None)
    assert not policy.allows(ARTIST, "create_structure", tree["w20"].id)


def test_a_personal_project_keeps_its_own_roles(tree):
    admin, project = tree["admin"], tree["project"]
    Grants(engine=admin).set_role(ARTIST.id, "artist")
    rights = Rights(None, admin)
    assert "create_structure" not in rights.capabilities(ARTIST, tree["w20"].id)
    artist = {"label": "Artist", "capabilities": ["create_structure"]}
    admin.annotate(project.id, field_for("roles", "artist"), artist)
    assert "create_structure" in rights.capabilities(ARTIST, tree["w20"].id)


def test_a_personal_project_creator_counts_as_a_remaining_owner(tree):
    grants = Grants(engine=tree["admin"])
    grants.set_role("bob", "owner")
    assert grants.owners() == ["admin", "bob"]
    grants.set_role("bob", "lead")  # the creator still owns the project
    assert grants.owners() == ["admin"]
    grants.set_role("bob", "owner")
    grants.set_role("bob", None)
    assert grants.owners() == ["admin"]


def test_a_personal_project_creator_owns_it_under_their_person_id(make_engine):
    eng = make_engine(Principal("anil", "Anil", "user"))
    eng.create_project("Demo")
    person = "0190aaaa-0000-7000-8000-000000000001"
    eng.adopt(Principal(person, "Anil", "user", ("anil", "login:anil")))
    grants = Grants(engine=eng)
    assert Rights(None, eng).role_names(eng.principal) == ["owner"]
    assert grants._is_owner()
    grants.set_role("bob", "admin")
    grants.set_role("bob", "owner")
    grants.set_role("bob", None)
    assert grants.owners() == ["anil"]
    with pytest.raises(PermissionDenied):
        grants.set_role("anil", "artist")
