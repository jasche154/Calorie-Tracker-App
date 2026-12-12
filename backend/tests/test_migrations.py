import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, event, text

import migrate
from database import Base, enable_foreign_keys


def make_engine(tmp_path):
    # Same setup as the app: every connection enforces foreign keys.
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    event.listen(engine, "connect", enable_foreign_keys)
    return engine


def make_legacy_database(engine):
    """A database as create_all left it before migrations existed, with one profile in it."""
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO profile (sex, age, height_cm, weight_kg, activity, goal, pace) "
            "VALUES ('male', 30, 180, 80, 'moderate', 'cut', 'moderate')"
        ))


def test_migrations_build_exactly_the_schema_the_models_describe(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    # A model change without a migration shows up here.
    assert differences == []


def test_database_from_before_migrations_is_adopted_with_its_data(tmp_path):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)

    migrate.upgrade(engine)

    with engine.connect() as connection:
        assert connection.execute(text("SELECT weight_kg FROM profile")).scalar() == 80
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() is not None


def test_upgrade_can_run_on_every_start(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)
    migrate.upgrade(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM alembic_version")).scalar() == 1


def test_foreign_keys_are_off_while_migrating_and_back_on_after(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    seen = {}
    real_upgrade = command.upgrade

    def spy(config, revision):
        seen["during"] = config.attributes["connection"].exec_driver_sql("PRAGMA foreign_keys").scalar()
        real_upgrade(config, revision)

    monkeypatch.setattr(command, "upgrade", spy)
    migrate.upgrade(engine)

    # Off, or a later migration that rebuilds a referenced table (SQLite's way of altering) would fail.
    assert seen["during"] == 0
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_failed_migration_puts_the_database_back_as_it_was(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)

    def half_done(config, revision):
        config.attributes["connection"].exec_driver_sql("CREATE TABLE half_done (id INTEGER)")
        raise RuntimeError("migration broke halfway")

    monkeypatch.setattr(command, "upgrade", half_done)
    with pytest.raises(RuntimeError, match="broke halfway"):
        migrate.upgrade(engine)

    with engine.connect() as connection:
        tables = {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "half_done" not in tables
        assert "alembic_version" not in tables  # so the next start tries again from the same point
        assert connection.execute(text("SELECT weight_kg FROM profile")).scalar() == 80


def test_no_backup_is_taken_when_there_is_nothing_to_migrate(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)  # fresh database: nothing worth backing up
    migrate.upgrade(engine)  # already current
    assert [p.name for p in tmp_path.iterdir()] == ["test.db"]
