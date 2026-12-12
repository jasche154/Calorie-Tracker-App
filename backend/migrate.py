"""Schema migrations. `upgrade()` runs on every start, so a new version of the
app upgrades an existing database in place instead of asking for it to be deleted.

To change the schema: edit models.py, then from backend/ run
    venv/Scripts/python migrate.py          (brings your own database up to date first)
    venv/Scripts/python -m alembic -c alembic.ini revision --autogenerate -m "what changed"
review the generated file in migrations/versions/ and commit it with the model change.
tests/test_migrations.py fails when a model changes without a migration.
"""
import logging
import shutil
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


def upgrade(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    is_sqlite = engine.dialect.name == "sqlite"
    db_file = _database_file(engine)
    backup = None

    with engine.connect() as connection:
        if not _is_behind(connection, config):
            return
        connection.rollback()
        if db_file and db_file.exists() and inspect(connection).get_table_names():
            # SQLite applies schema changes immediately, outside any transaction, so a migration
            # that fails halfway cannot be rolled back. Keep a copy to put back instead.
            backup = db_file.with_name(f"{db_file.stem}.pre-migration{db_file.suffix}")
            connection.rollback()
            shutil.copyfile(db_file, backup)
        if is_sqlite:
            # Altering a table in SQLite means rebuilding it (drop + recreate). With foreign keys
            # on, dropping a table that others point at fails. The pragma is ignored inside a
            # transaction, so it has to be switched before one starts.
            connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        try:
            _apply(connection, config)
            if is_sqlite:
                broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise RuntimeError(f"Migration left {len(broken)} rows pointing at missing rows: {broken[:5]}")
        except Exception:
            connection.rollback()
            connection.close()
            if backup:
                engine.dispose()
                shutil.copyfile(backup, db_file)
                logger.error("Migration failed; restored the database from %s", backup)
            raise
        finally:
            if is_sqlite and not connection.closed:
                connection.rollback()
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")


if __name__ == "__main__":
    from database import engine as app_engine

    upgrade(app_engine)
    print("Database is up to date.")
