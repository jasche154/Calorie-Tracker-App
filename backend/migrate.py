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


def _backup_to(db_file: Path, copy: Path) -> None:
    """Copy the database through SQLite's own backup, which takes its locks: the copy is
    consistent even if another process has the file open. The copy only appears under its
    real name once it is complete, so an interrupted backup can never pass for a good one."""
    partial = copy.with_name(copy.name + ".partial")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(db_file)) as src, closing(sqlite3.connect(partial)) as dst:
        src.backup(dst)
    partial.replace(copy)


def _restore_from(copy: Path, db_file: Path) -> None:
    """Write a copy back over the live database, in place. Going through SQLite (not a
    file rename) works while something else has the database open."""
    with closing(sqlite3.connect(copy)) as src, closing(sqlite3.connect(db_file)) as dst:
        src.backup(dst)


def _has_broken_references(connection: Connection) -> list:
    if connection.dialect.name != "sqlite":
        return []
    return list(connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall())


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
    # Checked before the commit that records the new version: a database is only ever
    # "up to date" if it also passed this.
    broken = _has_broken_references(connection)
    if broken:
        raise RuntimeError(f"Migration left {len(broken)} rows pointing at missing rows: {broken[:5]}")
    connection.commit()


def _remove_failed_first_setup(db_file: Path) -> None:
    """A brand-new database whose first setup failed: remove it so the next start begins clean."""
    try:
        db_file.unlink(missing_ok=True)
    except OSError:
        # Something else has the file open (common on Windows). Empty it instead, or the
        # next start would trip over the leftover tables.
        logger.warning("Could not delete %s; clearing its tables instead.", db_file, exc_info=True)
        with closing(sqlite3.connect(db_file)) as raw:
            leftovers = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            for (name,) in raw.execute(leftovers).fetchall():
                raw.execute(f'DROP TABLE IF EXISTS "{name}"')
            raw.commit()


def _undo(engine: Engine, db_file: Path | None, in_progress: Path | None) -> None:
    """Put the database back as it was before a failed upgrade. Never raises: the caller
    is about to re-raise the migration error, which is the one worth seeing."""
    if db_file is None:
        return
    engine.dispose()
    try:
        if in_progress is None:
            _remove_failed_first_setup(db_file)
            return
        _restore_from(in_progress, db_file)
        in_progress.unlink()
        logger.error("Migration failed; the database was restored to its state before the upgrade.")
    except Exception:
        # The good copy (if any) stays where it is and is restored at the next start.
        logger.critical("Migration failed and so did the clean-up. Last good copy: %s", in_progress, exc_info=True)


def _keep_as_pre_upgrade_copy(in_progress: Path, db_file: Path) -> None:
    kept = db_file.with_name(f"{db_file.stem}.pre-migration{db_file.suffix}")
    try:
        in_progress.replace(kept)
    except OSError:
        # The upgrade itself is done and committed; a locked old copy must not stop the app.
        # upgrade() tries again at the next start.
        logger.warning("Could not move %s to %s.", in_progress.name, kept.name, exc_info=True)


def upgrade(engine: Engine) -> None:
    """Bring the database to the latest schema. Runs in one process at a time (the app
    starts a single worker); it does not guard against two processes migrating at once."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    is_sqlite = engine.dialect.name == "sqlite"
    db_file = _database_file(engine)
    in_progress = db_file.with_name(f"{db_file.stem}.migrating{db_file.suffix}") if db_file else None
    left_over = bool(in_progress and in_progress.exists())

    with engine.connect() as connection:
        behind = _is_behind(connection, config)
        had_data = bool(inspect(connection).get_table_names())
        # A left-over copy next to an up-to-date, consistent database means the last upgrade
        # worked and only moving its safety copy aside failed. Anything else means it did not.
        finished = not behind and not _has_broken_references(connection)
        connection.rollback()
    if left_over and finished:
        _keep_as_pre_upgrade_copy(in_progress, db_file)
    if finished:
        return
    if left_over:
        # The last upgrade never finished (crash, or its restore failed). A copy under this
        # name is always complete, and it is the last good state.
        logger.warning("Found an unfinished upgrade; restoring %s before trying again.", in_progress.name)
        engine.dispose()
        _restore_from(in_progress, db_file)
        had_data = True
    elif in_progress and had_data:
        # SQLite applies schema changes immediately, outside any transaction, so a migration
        # that fails halfway cannot be rolled back. Keep a copy to put back instead.
        _backup_to(db_file, in_progress)

    with engine.connect() as connection:
        if is_sqlite:
            # Altering a table in SQLite means rebuilding it (drop + recreate). With foreign keys
            # on, dropping a table that others point at fails. The pragma is ignored inside a
            # transaction, so it has to be switched before one starts.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            _apply(connection, config)
            if is_sqlite:
                connection.rollback()
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        except BaseException:  # including Ctrl+C: never leave a half-migrated database behind
            connection.invalidate()  # foreign keys may still be off on it; keep it out of the pool
            _undo(engine, db_file, in_progress if had_data else None)
            raise

    if in_progress and in_progress.exists():
        _keep_as_pre_upgrade_copy(in_progress, db_file)


if __name__ == "__main__":
    from database import engine as app_engine

    upgrade(app_engine)
    print("Database is up to date.")
