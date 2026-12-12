"""Schema migrations. `upgrade()` runs on every start, so a new version of the
app upgrades an existing database in place instead of asking for it to be deleted.

To change the schema: edit models.py, then from backend/ run
    venv/Scripts/python -m alembic -c alembic.ini revision --autogenerate -m "what changed"
review the generated file in migrations/versions/ and commit it with the model change.
tests/test_migrations.py fails when a model changes without a migration."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
BASELINE = "0001"


def upgrade(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        tables = inspect(connection).get_table_names()
        if "alembic_version" not in tables and "profile" in tables:
            # Created by create_all before migrations existed: it already has the baseline schema.
            command.stamp(config, BASELINE)
        command.upgrade(config, "head")
