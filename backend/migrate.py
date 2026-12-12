"""Schema migrations. `upgrade()` runs on every start, so a new version of the
app upgrades an existing database in place instead of asking for it to be deleted.

To change the schema: edit models.py, then from backend/ run
    venv/Scripts/python migrate.py          (brings your own database up to date first)
    venv/Scripts/python -m alembic -c alembic.ini revision --autogenerate -m "what changed"
review the generated file in migrations/versions/ and commit it with the model change.
tests/test_migrations.py fails when a model changes without a migration.
"""
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, inspect

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
BASELINE = "0001"


def _database_file(engine: Engine) -> Path | None:
    """The SQLite file behind the engine, or None for in-memory and other databases."""
    name = engine.url.database
    if engine.dialect.name != "sqlite" or not name or name == ":memory:":
        return None
    return Path(name)


def _copy_database(source: Path, target: Path) -> None:
    """Copy through SQLite's own backup, which takes its locks: the copy is consistent
    even if another process has the file open, unlike a plain file copy."""
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def _is_behind(connection: Connection, config: Config) -> bool:
    head = ScriptDirectory.from_config(config).get_current_head()
    return MigrationContext.configure(connection).get_current_revision() != head


def _apply(connection: Connection, config: Config) -> None:
    config.attributes["connection"] = connection
    tables = inspect(connection).get_table_names()
    if "alembic_version" not in tables and "profile" in tables:
        # Created by create_all before migrations existed: it already has the baseline schema.
        command.stamp(config, BASELINE)
    command.upgrade(config, "head")
    connection.commit()
    if connection.dialect.name == "sqlite":
        broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(f"Migration left {len(broken)} rows pointing at missing rows: {broken[:5]}")


def _undo(engine: Engine, db_file: Path | None, in_progress: Path | None) -> None:
    """Put the database back as it was before a failed upgrade."""
    if db_file is None:
        return
    engine.dispose()
    if in_progress is None or not in_progress.exists():
        # It was a brand-new database: remove the half-built file so the next start begins clean.
        db_file.unlink(missing_ok=True)
        return
    try:
        _copy_database(in_progress, db_file)
        in_progress.unlink()
        logger.error("Migration failed; the database was restored to its state before the upgrade.")
    except Exception:
        # The good copy stays where it is and is restored at the next start (see upgrade()).
        logger.critical("Migration failed and the restore failed too. The last good copy is %s.", in_progress)


def upgrade(engine: Engine) -> None:
    """Bring the database to the latest schema. Runs in one process at a time (the app
    starts a single worker); it does not guard against two processes migrating at once."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    is_sqlite = engine.dialect.name == "sqlite"
    db_file = _database_file(engine)
    in_progress = db_file.with_name(f"{db_file.stem}.migrating{db_file.suffix}") if db_file else None

    if in_progress and in_progress.exists():
        # A previous upgrade never finished (crash, or its restore failed). That copy is the last good state.
        logger.warning("Found an unfinished upgrade; restoring %s before trying again.", in_progress.name)
        engine.dispose()
        _copy_database(in_progress, db_file)
        in_progress.unlink()

    with engine.connect() as connection:
        if not _is_behind(connection, config):
            return
        had_data = bool(inspect(connection).get_table_names())
        connection.rollback()
        if in_progress and had_data:
            # SQLite applies schema changes immediately, outside any transaction, so a migration
            # that fails halfway cannot be rolled back. Keep a copy to put back instead.
            _copy_database(db_file, in_progress)
        if is_sqlite:
            # Altering a table in SQLite means rebuilding it (drop + recreate). With foreign keys
            # on, dropping a table that others point at fails. The pragma is ignored inside a
            # transaction, so it has to be switched before one starts.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            _apply(connection, config)
        except BaseException:  # including Ctrl+C: never leave a half-migrated database behind
            connection.invalidate()  # this connection has foreign keys off; do not return it to the pool
            _undo(engine, db_file, in_progress if had_data else None)
            raise
        if is_sqlite:
            connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")

    if in_progress and in_progress.exists():
        # Keep the pre-upgrade copy as a safety net until the next upgrade replaces it.
        in_progress.replace(db_file.with_name(f"{db_file.stem}.pre-migration{db_file.suffix}"))


if __name__ == "__main__":
    from database import engine as app_engine

    upgrade(app_engine)
    print("Database is up to date.")
