import pytest
from fastapi import APIRouter
from sqlalchemy import ForeignKey, String, delete, func, insert, select, text, update
from sqlalchemy.orm import DeclarativeBase, Mapped, aliased, joinedload, mapped_column, relationship, selectinload
from starlette.routing import Mount, WebSocketRoute

from pet_manager.api.models import Space, SpaceScoped
from pet_manager.api.space_scope import SpaceSession, across_spaces, use_space


class ScopeBase(DeclarativeBase):
    pass


Space.__table__.to_metadata(ScopeBase.metadata)


class Parent(SpaceScoped, ScopeBase):
    __tablename__ = "scope_parents"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(40))
    children: Mapped[list["Child"]] = relationship(back_populates="parent")


class Child(SpaceScoped, ScopeBase):
    __tablename__ = "scope_children"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(40))
    parent_id: Mapped[int] = mapped_column(ForeignKey("scope_parents.id"))
    parent: Mapped[Parent] = relationship(back_populates="children")


@pytest.fixture
def scope_db(migrated_database):
    tables = [Parent.__table__, Child.__table__]
    ScopeBase.metadata.create_all(migrated_database, tables=tables)
    try:
        with SpaceSession(migrated_database, autoflush=False) as db:
            db.add_all(Space(id=number, kind="shared", name=str(number), created_by_account_id=1)
                       for number in (1, 2))
            db.flush()
            for number in (1, 2):
                with use_space(db, number):
                    db.add(Parent(id=number, label=str(number)))
                    db.flush()
                    db.add(Child(id=number, parent_id=1, label=str(number)))
                    db.flush()
                    db.commit()
            yield db
    finally:
        ScopeBase.metadata.drop_all(migrated_database, tables=tables)


def test_scoped_reads_filter_joins_aliases_relationships_and_subqueries(scope_db):
    db = scope_db
    with use_space(db, 1):
        assert db.scalars(select(Child.id)).all() == [1]
        child = aliased(Child)
        assert db.scalars(select(child.id)).all() == [1]
        assert db.execute(select(Parent.id, Child.id).join(Parent.children)).all() == [(1, 1)]
        assert db.scalars(select(Parent).join(Parent.children)).one().id == 1
        assert db.scalars(select(child.id).select_from(Parent).join(Parent.children.of_type(child))).all() == [1]
        for load in (selectinload, joinedload):
            db.expire_all()
            parent = db.execute(select(Parent).options(load(Parent.children))).unique().scalar_one()
            assert [child.id for child in parent.children] == [1]
        db.expire_all()
        assert [child.id for child in db.get(Parent, 1).children] == [1]
        assert db.scalar(select(func.count()).select_from(select(Child.id).subquery())) == 1
        assert db.scalar(select(func.count(Child.id))) == 1
        assert db.scalars(select(Child).with_only_columns(Child.id)).all() == [1]
        assert db.scalars(select(Child.id).where(Child.id.in_(select(child.id)))).all() == [1]

    with use_space(db, 2):
        assert db.scalars(select(Child.id)).all() == [2]
        assert db.get(Child, 1) is None
        assert db.get(Child, 2).parent is None


def test_no_scope_fails_for_reads_even_with_an_identity_cache(scope_db):
    db = scope_db
    with across_spaces(db):
        foreign = db.get(Child, 2)
        assert db.scalars(select(Child.id).order_by(Child.id)).all() == [1, 2]
    assert foreign not in db
    with pytest.raises(RuntimeError, match="requires a current space"):
        db.get(Child, 2)
    for statement in (
        select(Parent), select(Child.id), select(func.count()).select_from(Child),
        select(Child).with_only_columns(Child.label),
        select(func.count()).select_from(select(Child.id).subquery()),
        update(Child).values(label="outside"), delete(Child), insert(Child),
    ):
        with pytest.raises(RuntimeError, match="requires a current space"):
            db.execute(statement)

    with use_space(db, 1):
        assert db.get(Child, 1).id == 1
        assert db.get(Child, 2) is None
        with pytest.raises(RuntimeError, match="Cannot attach"):
            db.add(foreign)


def test_scope_fails_closed_for_unmapped_fragments(scope_db):
    db = scope_db
    with use_space(db, 1):
        for statement in (
            select(Child.__table__), update(Child.__table__).values(label="other"), delete(Child.__table__),
            select(Parent).where(Parent.id.in_(select(Child.__table__.c.parent_id))),
            select(Parent).join(Child.__table__.alias(), Parent.id == Child.id),
            select(Parent.id).select_from(Child.__table__),
            select(Child).where(text("1 = 1")), text("SELECT id FROM scope_children"),
        ):
            with pytest.raises(RuntimeError, match="ORM|Textual SQL"):
                db.execute(statement)


def test_scope_fills_inserts_and_scopes_unit_of_work_and_bulk_dml(scope_db):
    db = scope_db
    with use_space(db, 1):
        child = Child(id=3, parent_id=1, label="new")
        db.add(child)
        db.flush()
        assert child.space_id == 1
        db.get(Child, 1).label = "instance"
        db.flush()
        assert db.execute(update(Child).where(Child.id.in_([1, 2])).values(label="bulk")).rowcount == 1
        db.get(Parent, 1).label = "pending other write"
        db.execute(update(Child), [{"id": 1, "label": "pk local"}, {"id": 2, "label": "pk foreign"}])
        assert db.get(Child, 1).label == "pk local"
        assert db.get(Parent, 1).label == "pending other write"
        assert db.execute(delete(Child).where(Child.id.in_([2, 3]))).rowcount == 1
        db.delete(db.get(Child, 1))
        db.commit()
    with across_spaces(db):
        assert db.get(Parent, 1).label == "pending other write"
        remaining, = db.scalars(select(Child))
        assert (remaining.id, remaining.space_id, remaining.label) == (2, 2, "2")


def test_scope_blocks_explicit_moves_and_foreign_writes(scope_db):
    db = scope_db
    with use_space(db, 1):
        for statement, args in (
            (update(Child).values(space_id=2), None),
            (update(Child).values({Child.space_id: Child.space_id + 1}), None),
            (update(Child), [{"id": 1, "space_id": 2}, {"id": 2, "space_id": 1}]),
        ):
            with pytest.raises(RuntimeError, match="cannot move"):
                db.execute(statement, args)
        with pytest.raises(RuntimeError, match="join another table"):
            db.execute(update(Child).where(Parent.id == 2).values(label=Parent.label))
        with pytest.raises(RuntimeError, match="scoped ORM"):
            db.bulk_update_mappings(Child, [{"id": 2, "label": "foreign"}])
        with pytest.raises(RuntimeError, match="scoped ORM"):
            db.bulk_insert_mappings(Child, [])
        with pytest.raises(RuntimeError, match="scoped ORM"):
            db.bulk_save_objects([Child(parent_id=1, label="bulk")])

        db.add(Child(id=4, space_id=2, parent_id=1, label="foreign"))
        with pytest.raises(RuntimeError, match="different space"):
            db.flush()
        db.rollback()
        db.get(Child, 1).space_id = 2
        with pytest.raises(RuntimeError, match="outside the current"):
            db.flush()
        db.rollback()

    db.add(Child(id=4, parent_id=1, label="missing scope"))
    with pytest.raises(RuntimeError, match="requires a current space"):
        db.flush()
    db.rollback()


def _registered_routes(routes, prefix=""):
    for route in routes:
        include = getattr(route, "include_context", None)
        if include is not None:
            yield from _registered_routes(include.included_router.routes, prefix + include.prefix)
        elif isinstance(route, Mount):
            yield from _registered_routes(route.routes, prefix + route.path)
        elif isinstance(route, WebSocketRoute):
            yield "WEBSOCKET", prefix + route.path
        else:
            for method in getattr(route, "methods", ()):
                yield method, prefix + route.path


def _business_routes(app):
    non_business = {
        (method, path)
        for method in ("GET", "HEAD")
        for path in ("/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")
    }
    return set(_registered_routes(app.routes)) - non_business


def test_every_business_route_has_an_explicit_space_policy(app):
    expected = {
        ("GET", "/api/auth/config"): "public deployment discovery",
        ("POST", "/api/auth/session"): "redeemed login identity",
        ("DELETE", "/api/auth/session"): "current local session",
        ("GET", "/api/auth/sessions"): "own active devices",
        ("DELETE", "/api/auth/sessions/{session_id}"): "own session only",
        ("POST", "/api/auth/sessions/revoke-others"): "own other sessions",
        ("GET", "/api/account"): "own local profile",
        ("PATCH", "/api/account"): "own locked local account",
        ("GET", "/api/health/account-sync"): "public freshness status",
        ("POST", "/api/internal/account-changed"): "authorized status hint",

        ("GET", "/api/spaces"): "own memberships across spaces",
        ("POST", "/api/spaces"): "create for signed-in account",
        ("GET", "/api/spaces/import-candidates"): "own Stock Manager households and invitation status",
        ("POST", "/api/spaces/import"): "create from own Stock Manager households",
        ("GET", "/api/spaces/{space_id}/invite-candidates"): "member of the path and source spaces",
        ("GET", "/api/spaces/{space_id}/invites"): "member of path space",
        ("POST", "/api/spaces/{space_id}/invites"): "member of locked path space",
        ("DELETE", "/api/spaces/{space_id}/invites/{invite_id}"): "member of locked path space after claim",
        ("POST", "/api/spaces/join"): "space identified by the invitation code digest",
        ("GET", "/api/invitations"): "invitations addressed to the current account",
        ("POST", "/api/invitations/{invitation_id}/accept"): "addressed to the current account after claim",
        ("POST", "/api/invitations/{invitation_id}/decline"): "addressed to the current account after claim",
        ("PATCH", "/api/spaces/{space_id}"): "member of path space",
        ("POST", "/api/spaces/{space_id}/leave"): "member of path space after claim",
        ("DELETE", "/api/spaces/{space_id}/members/{member_id}"): "remover in path space after claim",
        ("GET", "/api/household-settings"): "header space member",
        ("PATCH", "/api/household-settings"): "header space member before replay and under lock",
        ("GET", "/api/activity"): "header space member in the page query",
        ("GET", "/api/trash"): "header space member in the trash query",
        ("POST", "/api/trash/{kind}/{record_id}/restore"): "header space member before replay and under lock",
        ("GET", "/api/members"): "header space member",
        ("PATCH", "/api/members/{member_id}"): "own membership in header space",
    }
    assert _business_routes(app) == set(expected)


def test_route_inventory_includes_hidden_routes_and_all_methods(app):
    router = APIRouter()

    @router.options("/hidden", include_in_schema=False)
    def hidden():
        return {}

    app.include_router(router, prefix="/api")
    assert "/api/hidden" not in app.openapi()["paths"]
    assert ("OPTIONS", "/api/hidden") in _business_routes(app)
