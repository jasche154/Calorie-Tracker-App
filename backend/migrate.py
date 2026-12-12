"""Schema migrations. `upgrade()` runs on every start, so a new version of the
app upgrades an existing database in place instead of asking for it to be deleted.

Each upgrade runs in a single SQLite transaction: if any step fails, the database
is left exactly as it was. Before upgrading a database that holds data, a copy is
saved next to it as `<name>.pre-migration.db`; nothing restores it automatically,
it is there in case an upgrade that "worked" turns out to be wrong.

To change the schema: edit models.py, then from backend/ run
    venv/Scripts/python migrate.py          (brings your own database up to date first)
    venv/Scripts/python -m alembic -c alembic.ini revision --autogenerate -m "what changed"
review the generated file in migrations/versions/ and commit it with the model change.
tests/test_migrations.py fails when a model changes without a migration.
"""
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, inspect

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
BASELINE = "0001"
# How long a second process waits for one that is already migrating before giving up.
LOCK_WAIT_MS = 60_000


def _database_file(engine: Engine) -> Path | None:
    """The SQLite file behind the engine, or None for in-memory and other databases."""
    name = engine.url.database
    if engine.dialect.name != "sqlite" or not name or name == ":memory:":
        return None
    return Path(name)


def _save_pre_upgrade_copy(db_file: Path) -> None:
    """Copy the database through SQLite's own backup, which reads a consistent snapshot.
    The copy only gets its real name once complete, so an interrupted copy is never
    mistaken for a good one."""
    copy = db_file.with_name(f"{db_file.stem}.pre-migration{db_file.suffix}")
    partial = copy.with_name(copy.name + ".partial")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(db_file)) as src, closing(sqlite3.connect(partial)) as dst:
        src.backup(dst)
    partial.replace(copy)


def _is_behind(connection: Connection, config: Config) -> bool:
    head = ScriptDirectory.from_config(config).get_current_head()
    return MigrationContext.configure(connection).get_current_revision() != head


def _rows_with_missing_parents(connection: Connection) -> set[tuple]:
    return {(table, rowid) for table, rowid, *_ in connection.exec_driver_sql("PRAGMA foreign_key_check")}


@contextmanager
def _one_sqlite_transaction(connection: Connection) -> Iterator[None]:
    """Everything inside commits together or not at all, schema changes included.

    Python's sqlite3 driver normally commits before every CREATE/ALTER/DROP, which is what
    makes a half-applied migration possible. Here the driver's own transaction handling is
    switched off and BEGIN/COMMIT are issued by hand, so SQLite's transactional DDL applies.
    BEGIN IMMEDIATE also makes a second process wait instead of migrating at the same time.
    """
    raw = connection.connection.driver_connection
    connection.rollback()
    driver_mode = raw.isolation_level
    raw.isolation_level = None
    try:
        # Altering a table in SQLite means rebuilding it (drop + recreate), and with foreign
        # keys on, dropping a table that others point at fails. The pragma is ignored inside
        # a transaction, so it is switched before BEGIN.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        usual_wait_ms = connection.exec_driver_sql("PRAGMA busy_timeout").scalar()
        connection.exec_driver_sql(f"PRAGMA busy_timeout={LOCK_WAIT_MS}")
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            already_broken = _rows_with_missing_parents(connection)
            yield
            # Rows that pointed nowhere before (older versions did not enforce foreign keys)
            # are not this upgrade's doing and must not stop the app from starting.
            newly_broken = _rows_with_missing_parents(connection) - already_broken
            if newly_broken:
                raise RuntimeError(f"Migration left rows pointing at missing rows: {sorted(newly_broken)[:5]}")
            connection.exec_driver_sql("COMMIT")
        except BaseException:  # including Ctrl+C
            # SQLite may already have rolled back by itself (disk full, I/O error); a second
            # ROLLBACK would then fail and hide the real error.
            if raw.in_transaction:
                connection.exec_driver_sql("ROLLBACK")
            raise
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        # This connection goes back to the app's pool: requests must not inherit the long wait.
        connection.exec_driver_sql(f"PRAGMA busy_timeout={int(usual_wait_ms)}")
        raw.isolation_level = driver_mode
        connection.rollback()  # resets SQLAlchemy's own bookkeeping; nothing is pending
    except BaseException:
        connection.invalidate()  # its settings are in an unknown state: never reuse it
        raise


@contextmanager
def _one_transaction(connection: Connection) -> Iterator[None]:
    if connection.dialect.name == "sqlite":
        with _one_sqlite_transaction(connection):
            yield
        return
    try:  # other databases roll schema changes back with an ordinary transaction
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _apply(connection: Connection, config: Config) -> None:
    config.attributes["connection"] = connection
    tables = inspect(connection).get_table_names()
    if "alembic_version" not in tables and "profile" in tables:
        # Created by create_all before migrations existed: it already has the baseline schema.
        command.stamp(config, BASELINE)
    command.upgrade(config, "head")


def upgrade(engine: Engine) -> None:
    """Bring the database to the latest schema. Safe to call on every start."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    db_file = _database_file(engine)

    with engine.connect() as connection:
        if not _is_behind(connection, config):
            return  # the usual case: nothing to do, and no write lock taken

    with engine.connect() as connection, _one_transaction(connection):
        # Checked again now that the write lock is held: another process may have just done it.
        if not _is_behind(connection, config):
            return
        if db_file and inspect(connection).get_table_names():
            # Taken under the lock, so it is always the state right before this upgrade and
            # never a copy of a database some other process has already upgraded.
            _save_pre_upgrade_copy(db_file)
        _apply(connection, config)


if __name__ == "__main__":
    from database import engine as app_engine

    upgrade(app_engine)
    print("Database is up to date.")
