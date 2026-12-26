"""Constrain space-bound ORM statements and unit-of-work changes."""

from contextlib import contextmanager

from sqlalchemy import Table, event, inspect
from sqlalchemy.orm import Session, with_loader_criteria
from sqlalchemy.sql import Select
from sqlalchemy.sql.selectable import Alias, Join
from sqlalchemy.sql.elements import ColumnClause, TextClause
from sqlalchemy.sql.visitors import iterate

from pet_manager.api.models import SpaceScoped
from pet_manager.api.trash_models import Trashable

_LIVE_TRASHABLE_ROWS = with_loader_criteria(
    Trashable, lambda model: model.deleted_at.is_(None), include_aliases=True,
)


class SpaceSession(Session):
    def get(self, entity, ident, **kwargs):
        scope = _scoped_model(entity) and not self.info.get("space_bypass")
        space_id = current_space(self) if scope else None
        row = super().get(entity, ident, **kwargs)
        # Identity-map hits need a check even when no statement is emitted.
        if row is not None and scope and row.space_id != space_id:
            return None
        if isinstance(row, Trashable) and kwargs.get("execution_options", {}).get("include_deleted") is not True:
            if row.deleted_at is not None:
                return None
        return row

    def bulk_update_mappings(self, mapper, mappings):
        _check_legacy_trash_bulk([mapper])
        _check_legacy_bulk(self, [mapper])
        return super().bulk_update_mappings(mapper, mappings)

    def bulk_insert_mappings(self, mapper, mappings, **kwargs):
        _check_legacy_bulk(self, [mapper])
        return super().bulk_insert_mappings(mapper, mappings, **kwargs)

    def bulk_save_objects(self, objects, **kwargs):
        objects = list(objects)
        _check_legacy_trash_bulk(type(row) for row in objects)
        _check_legacy_bulk(self, (type(row) for row in objects))
        return super().bulk_save_objects(objects, **kwargs)


def _scoped_model(entity) -> bool:
    mapper = inspect(entity, raiseerr=False)
    return issubclass(getattr(mapper, "class_", object), SpaceScoped)


def _trashable_model(entity) -> bool:
    mapper = inspect(entity, raiseerr=False)
    return issubclass(getattr(mapper, "class_", object), Trashable)


def _check_legacy_trash_bulk(entities) -> None:
    if any(map(_trashable_model, entities)):
        raise RuntimeError("Use ORM statements for bulk trashable writes")


def _check_legacy_bulk(db, entities) -> None:
    if not db.info.get("space_bypass") and any(_scoped_model(entity) for entity in entities):
        raise RuntimeError("Use scoped ORM statements for bulk space writes")


def current_space(db: Session) -> int:
    if "space_id" not in db.info:
        raise RuntimeError("Space data requires a current space")
    return db.info["space_id"]


def _forget_space_data(db: Session) -> None:
    if any(isinstance(row, SpaceScoped) for collection in (db.new, db.dirty, db.deleted) for row in collection):
        raise RuntimeError("Flush pending space data before changing scopes")
    # Keep lazy relationships and identity-map hits from crossing scope boundaries.
    for row in list(db.identity_map.values()):
        if isinstance(row, SpaceScoped):
            db.expunge(row)
        else:
            related = [
                relation.key for relation in inspect(row).mapper.relationships
                if issubclass(relation.mapper.class_, SpaceScoped)
            ]
            if related:
                db.expire(row, related)


@contextmanager
def _scope(db: Session, key: str, value):
    previous = db.info.get(key)
    if previous == value:
        yield
        return
    _forget_space_data(db)
    db.info[key] = value
    try:
        yield
    finally:
        if previous is None:
            db.info.pop(key, None)
        else:
            db.info[key] = previous
        if not any(db.new) and not any(db.dirty) and not any(db.deleted):
            _forget_space_data(db)


def use_space(db: Session, space_id: int):
    return _scope(db, "space_id", space_id)


def across_spaces(db: Session):
    return _scope(db, "space_bypass", True)


def _space_table(table) -> bool:
    if not hasattr(table, "c"):
        return False
    column = table.c.get("space_id")
    return column is not None and any(fk.target_fullname == "spaces.id" for fk in column.foreign_keys)


def _uses_space(statement) -> bool:
    return _uses_table(statement, _space_table)


def _trash_table(table) -> bool:
    return hasattr(table, "c") and "deleted_at" in table.c and "deleted_by_member_id" in table.c


def _uses_table(statement, check, *, include_columns=False) -> bool:
    return any(
        (isinstance(node, Table) and check(node))
        or (include_columns and isinstance(node, ColumnClause) and check(node.table))
        for node in iterate(statement)
    )


def _joined_sources(source):
    if isinstance(source, Join):
        yield from _joined_sources(source.left)
        yield from _joined_sources(source.right)
    else:
        yield source


def _local_nodes(statement):
    pending = list(statement.get_children())
    seen = set()
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        if not isinstance(node, (Select, Table, Alias)):
            pending.extend(node.get_children())


def _check_write_sources(
    statement, table_check=_space_table, message="Space writes that join another table require explicit access",
) -> None:
    for node in _local_nodes(statement):
        source = node.table if isinstance(node, ColumnClause) else node
        if (
            isinstance(source, (Table, Alias)) and table_check(source)
            and source != statement.table
        ):
            raise RuntimeError(message)


def _check_orm_sources(statement, table_check=_space_table, model_check=_scoped_model, label="Space") -> None:
    for query in (node for node in iterate(statement) if isinstance(node, Select)):
        if not _uses_table(query, table_check):
            continue
        mapped = {
            getattr(node, "table", node) for node in _local_nodes(query)
            if model_check(node._annotations.get("parentmapper"))
        }
        # Resolve the ORM joins before inspecting their sources. Relationship targets
        # are attributes in the original statement and ORM aliases in the final join.
        for source in (item for root in query.get_final_froms() for item in _joined_sources(root)):
            if (
                isinstance(source, (Table, Alias))
                and table_check(source)
                and source not in mapped
                and not model_check(source._annotations.get("parentmapper"))
            ):
                raise RuntimeError(f"{label} queries require mapped ORM sources")


def _moves_space(state) -> bool:
    statement = state.statement
    assignments = (
        *(getattr(statement, "_values", None) or {}),
        *(key for key, _ in (getattr(statement, "_ordered_values", None) or ())),
    )
    if any(getattr(key, "key", key) == "space_id" for key in assignments):
        return True
    parameters = state.parameters
    if isinstance(parameters, dict):
        parameters = [parameters]
    return any("space_id" in row for row in parameters or ())


@event.listens_for(SpaceSession, "do_orm_execute")
def _scope_statements(state):
    db = state.session
    filters_trash = _filter_deleted(state)
    if db.info.get("space_bypass"):
        if filters_trash and state.is_update and state.is_executemany:
            return _filtered_bulk_update(state)
        return
    statement = state.statement
    if any(isinstance(node, TextClause) for node in iterate(statement)):
        raise RuntimeError("Textual SQL requires explicit cross-space access")
    if not _uses_space(statement):
        return
    space_id = current_space(db)
    if not state.is_orm_statement or state.is_insert:
        raise RuntimeError("Use ORM queries and Session.add for space data")
    _check_orm_sources(statement)
    if state.is_update and _moves_space(state):
        raise RuntimeError("Space data cannot move between spaces")
    state.statement = statement.options(
        with_loader_criteria(
            SpaceScoped, lambda model: model.space_id == space_id,
            include_aliases=True,
        ),
    )
    if state.is_update or state.is_delete:
        if not _scoped_model(state.bind_mapper):
            raise RuntimeError("Bulk space writes require a mapped space target")
        _check_write_sources(statement)
        state.statement = state.statement.where(state.bind_mapper.class_.space_id == space_id)
    if state.is_update and state.is_executemany:
        return _filtered_bulk_update(state)


def _filter_deleted(state) -> bool:
    if state.execution_options.get("include_deleted") is True:
        return False
    statement = state.statement
    if state.is_from_statement and any(map(_trashable_model, state.all_mappers)):
        raise RuntimeError("Trashable queries require mapped ORM sources")
    if state.is_select:
        if _uses_table(statement, _trash_table):
            if not state.is_orm_statement:
                raise RuntimeError("Trashable queries require mapped ORM sources")
            _check_orm_sources(statement, _trash_table, _trashable_model, "Trashable")
        if state.is_orm_statement and not state.is_from_statement:
            # Joined eager loads can introduce trashable tables during ORM compilation.
            state.statement = statement.options(_LIVE_TRASHABLE_ROWS)
    if (state.is_update or state.is_delete) and _uses_table(statement, _trash_table, include_columns=True):
        if not state.is_orm_statement:
            raise RuntimeError("Trashable writes require mapped ORM targets")
        _check_write_sources(statement, _trash_table, "Trashable write sources require mapped ORM subqueries")
        _check_orm_sources(statement, _trash_table, _trashable_model, "Trashable")
        state.statement = statement.options(_LIVE_TRASHABLE_ROWS)
        if _trashable_model(state.bind_mapper):
            # Bulk updates by primary key also need an explicit predicate.
            if state.is_update and state.is_executemany:
                state.statement = state.statement.where(state.bind_mapper.class_.deleted_at.is_(None))
            return True
    return False


def _filtered_bulk_update(state):
    db = state.session
    # Preserve pending ORM writes and reload changed rows after the bulk operation.
    db.flush()
    state.update_execution_options(synchronize_session=False)
    result = state.invoke_statement()
    for row in db.identity_map.values():
        if isinstance(row, state.bind_mapper.class_):
            db.expire(row)
    return result


@event.listens_for(SpaceSession, "loaded_as_persistent")
def _guard_loaded_row(db, row):
    if isinstance(row, SpaceScoped) and not db.info.get("space_bypass"):
        space_id = current_space(db)
        value = inspect(row).dict.get("space_id")
        if value is not None and value != space_id:
            raise RuntimeError("Loaded data from a different space")


@event.listens_for(SpaceSession, "before_attach")
def _guard_attached_row(db, row):
    if isinstance(row, SpaceScoped) and not db.info.get("space_bypass") and inspect(row).detached:
        if inspect(row).dict.get("space_id") != current_space(db):
            raise RuntimeError("Cannot attach data from a different space")


@event.listens_for(SpaceSession, "before_flush")
def _scope_changes(db, _flush_context, _instances):
    if db.info.get("space_bypass"):
        return
    for row in db.new:
        if isinstance(row, SpaceScoped):
            space_id = current_space(db)
            if row.space_id is None:
                row.space_id = space_id
            elif row.space_id != space_id:
                raise RuntimeError("Cannot create data in a different space")
    for row in db.dirty | db.deleted:
        if isinstance(row, SpaceScoped) and (
            row.space_id != current_space(db) or inspect(row).attrs.space_id.history.has_changes()
        ):
            raise RuntimeError("Cannot change data outside the current space")
