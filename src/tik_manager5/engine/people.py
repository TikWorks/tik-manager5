"""People in the studio (decision 0013): ``principal`` records under the studio record.

A person has a UUIDv7 id that is never reused. Everything that changes about them is an
annotation, so it has history: ``label`` renames, ``login`` lists their OS logins (how a
machine knows it is them), ``email``, ``initials``, ``aliases`` (older ids that are them too),
``restricted`` (only what their grants give) and ``deleted`` (they left: deactivated, never
removed, so their work still reads "Jane Doe (inactive)"). Live names and every login are
unique, compared case-insensitively. No password or hash is ever stored.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import PermissionDenied, RecordExists, RecordNotFound
from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.auth import PRINCIPAL_TYPES, Principal
from tik_manager5.engine.errors import InvalidName, NameCollision, WrongKind
from tik_manager5.engine.settings import STUDIO_RECORD_ID

if TYPE_CHECKING:
    from tik_manager5.engine.settings import Studio

__all__ = ["Person", "People", "NEWCOMER_PREFIX", "newcomer_id", "login_key"]

#: A login the studio does not know acts as ``login:<login>`` (a newcomer).
NEWCOMER_PREFIX = "login:"


def login_key(login: str) -> str:
    """How logins compare: casefolded, the domain kept (``studiox\\akutlu``)."""
    return str(login or "").strip().casefold()


def newcomer_id(login: str) -> str:
    return NEWCOMER_PREFIX + login_key(login)


@dataclass(frozen=True)
class Person:
    """A studio person as the studio's records say now."""

    id: str
    name: str
    type: str = "user"
    email: str = ""
    initials: str = ""
    logins: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    restricted: bool = False
    active: bool = True
    created_by: str = ""

    def principal(self) -> Principal:
        """The person as the engine acts: their older ids (a bare login, ``login:<login>``
        from when they were a newcomer, imported names) are aliases, so ``is_me`` keeps
        their earlier work theirs."""
        older = [*self.aliases, *self.logins, *(newcomer_id(lg) for lg in self.logins)]
        return Principal(self.id, self.name, self.type, tuple(dict.fromkeys(older)))

    @property
    def display_name(self) -> str:
        return self.name if self.active else f"{self.name} (inactive)"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "email": self.email,
            "initials": self.initials,
            "logins": list(self.logins),
            "aliases": list(self.aliases),
            "restricted": self.restricted,
            "active": self.active,
            "display_name": self.display_name,
        }


class People:
    """The studio's people. Reads go through the studio's index; writes are records and
    annotations in the studio store (``Studio.annotate``), so a studio folder only admins
    can write really protects them."""

    def __init__(self, studio: Studio):
        self.studio = studio

    # Reading -------------------------------------------------------------------------------
    def _engine(self):
        engine = self.studio._fresh()
        if engine is None or engine.index.find(STUDIO_RECORD_ID) is None:
            return None
        return engine

    def _person(self, engine, record: Record) -> Person:
        index = engine.index
        return Person(
            id=record.id,
            name=index.label(record.id),
            type=str(record.body.get("principal_type") or "user"),
            email=str(index.value(record.id, "email", record.body.get("email") or "") or ""),
            initials=str(
                index.value(record.id, "initials", record.body.get("initials") or "") or ""
            ),
            logins=tuple(index.value(record.id, "login", None) or ()),
            aliases=tuple(index.value(record.id, "aliases", None) or ()),
            restricted=bool(index.value(record.id, "restricted", False)),
            active=not index.is_deleted(record.id),
            created_by=record.created_by,
        )

    def list(self, *, include_inactive: bool = True) -> list[Person]:
        """Everyone, by name (inactive people last)."""
        engine = self._engine()
        if engine is None:
            return []
        people = [
            self._person(engine, r)
            for r in engine.index.records("principal")
            if r.parent_id == STUDIO_RECORD_ID
        ]
        people = [p for p in people if include_inactive or p.active]
        return sorted(people, key=lambda p: (not p.active, p.name.casefold(), p.id))

    def get(self, person_id: str) -> Person:
        engine = self._engine()
        record = None if engine is None else engine.index.find(person_id)
        if record is None or record.kind != "principal" or record.parent_id != STUDIO_RECORD_ID:
            raise RecordNotFound(f"{person_id} is not a person of this studio")
        return self._person(engine, record)

    def find(self, person_id: str) -> Person | None:
        try:
            return self.get(person_id)
        except RecordNotFound:
            return None

    def by_login(self, login: str) -> Person | None:
        """The live person this OS login belongs to, or None (a newcomer)."""
        key = login_key(login)
        if not key:
            return None
        return next((p for p in self.list(include_inactive=False) if key in p.logins), None)

    def by_name(self, name: str) -> Person | None:
        key = naming.collision_key(name)
        return next(
            (p for p in self.list(include_inactive=False) if naming.collision_key(p.name) == key),
            None,
        )

    def lookup(self, ref: str) -> Person | None:
        """A live person by id, login or name (what ``--user`` or a launcher names)."""
        found = self.find(ref)
        if found is not None and found.active:
            return found
        return self.by_login(ref) or self.by_name(ref)

    # Writing -------------------------------------------------------------------------------
    def _check_name(self, name: str, ignore: str | None = None) -> str:
        name = str(name or "").strip()
        if not name:
            raise InvalidName("a person needs a name")
        taken = self.by_name(name)
        if taken is not None and taken.id != ignore:
            raise NameCollision(
                name, taken.name, taken.id, f"{taken.name} is already a person of this studio"
            )
        return name

    def _check_logins(self, logins: Iterable[str], ignore: str | None = None) -> list[str]:
        keys = [login_key(lg) for lg in logins if login_key(lg)]
        for key in keys:
            owner = self.by_login(key)
            if owner is not None and owner.id != ignore:
                raise NameCollision(
                    key, owner.name, owner.id, f"login {key!r} already belongs to {owner.name}"
                )
        return list(dict.fromkeys(keys))

    def add(
        self,
        name: str,
        *,
        logins: Iterable[str] = (),
        email: str = "",
        initials: str = "",
        principal_type: str = "user",
        aliases: Iterable[str] = (),
        id: str | None = None,  # noqa: A002 - a derived id: racing founders write one person
    ) -> Person:
        """Add a person (one ``principal`` record, then their logins and contact)."""
        if principal_type not in PRINCIPAL_TYPES:
            raise ValueError(f"principal_type must be one of {sorted(PRINCIPAL_TYPES)}")
        with self.studio._lock:
            self.studio._require()
            self.studio.authorize("manage_access")
            name = self._check_name(name)
            keys = self._check_logins(logins)
            engine = self.studio.engine()
            body = {"name": name, "principal_type": principal_type}
            record = Record.new(
                "principal", STUDIO_RECORD_ID, self.studio.principal.id, body, id=id
            )
            try:
                record = self.studio._write(engine, record)
            except RecordExists:
                engine.refresh()
                return self._person(engine, engine.index.get(record.id))
            for field, value in (
                ("login", keys),
                ("email", email),
                ("initials", initials),
                ("aliases", list(aliases)),
            ):
                if value:
                    self.studio.annotate(record.id, field, value, reserved=True)
            self.studio.expire()
            return self.get(record.id)

    def _set(self, person_id: str, field: str, value: Any) -> Person:
        self.get(person_id)
        self.studio.authorize("manage_access")
        self.studio.annotate(person_id, field, value, reserved=field not in ("label", "deleted"))
        self.studio.expire()
        return self.get(person_id)

    def bind_login(self, person_id: str, login: str) -> Person:
        """Add an OS login to a person: that login acts as them on every machine."""
        person = self.get(person_id)
        keys = self._check_logins([login], ignore=person_id)
        if not keys:
            raise InvalidName("give a login")
        return self._set(person_id, "login", list(dict.fromkeys([*person.logins, *keys])))

    def unbind_login(self, person_id: str, login: str) -> Person:
        person = self.get(person_id)
        return self._set(person_id, "login", [lg for lg in person.logins if lg != login_key(login)])

    def rename(self, person_id: str, name: str) -> Person:
        return self._set(person_id, "label", self._check_name(name, ignore=person_id))

    def set_email(self, person_id: str, email: str) -> Person:
        return self._set(person_id, "email", email)

    def set_initials(self, person_id: str, initials: str) -> Person:
        return self._set(person_id, "initials", initials)

    def set_restricted(self, person_id: str, restricted: bool) -> Person:
        return self._set(person_id, "restricted", bool(restricted))

    def add_alias(self, person_id: str, alias: str) -> Person:
        person = self.get(person_id)
        return self._set(person_id, "aliases", list(dict.fromkeys([*person.aliases, alias])))

    def deactivate(self, person_id: str) -> Person:
        """They left: a ``deleted`` annotation. Their records stay theirs, and they hold
        nothing anywhere any more (their grants and assignments end with it). Nobody
        deactivates themselves or the studio's last owner."""
        from tik_manager5.engine.grants import Grants, Rights

        person = self.get(person_id)
        me = Rights(self.studio).person_for(self.studio.principal)
        if me is not None and me.id == person.id:
            raise PermissionDenied("nobody deactivates themselves: ask another owner")
        owners = Grants(self.studio).owners()
        if person.id in owners and len(owners) == 1:
            raise PermissionDenied(
                f"{person.name} is the studio's last owner: make someone else owner first"
            )
        return self._set(person_id, "deleted", True)

    def reactivate(self, person_id: str) -> Person:
        person = self.get(person_id)
        if person.active:
            return person
        self._check_name(person.name, ignore=person_id)
        self._check_logins(person.logins, ignore=person_id)
        return self._set(person_id, "deleted", False)

    def label_of(self, principal_id: str) -> str:
        """How the hub names whoever wrote a record: a person's name ("(inactive)" when
        they left), a newcomer's login, or the id as it is."""
        person = self.find(principal_id)
        if person is not None:
            return person.display_name
        if principal_id.startswith(NEWCOMER_PREFIX):
            return principal_id[len(NEWCOMER_PREFIX) :]
        return principal_id


def require_person(people: People, ref: str) -> Person:
    found = people.lookup(ref)
    if found is None:
        raise WrongKind(f"{ref!r} is not a person of this studio")
    return found
