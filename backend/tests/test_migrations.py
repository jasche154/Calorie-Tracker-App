import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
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
    """A database as create_all left it before migrations existed: the baseline tables,
    no alembic_version, and some data that points at other rows."""
    config = Config()
    config.set_main_option("script_location", str(migrate.MIGRATIONS_DIR))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, migrate.BASELINE)
        for statement in (
            "DROP TABLE alembic_version",
            "INSERT INTO profile (sex, age, height_cm, weight_kg, activity, goal, pace) "
            "VALUES ('male', 30, 180, 80, 'moderate', 'cut', 'moderate')",
            "INSERT INTO foods (id, name, source, calories, protein, carbs, fat, fiber) "
            "VALUES (1, 'Rice', 'custom', 130, 2.7, 28, 0.3, 0.4)",
            "INSERT INTO food_log (date, food_id, grams) VALUES ('2026-10-01', 1, 200)",
            "INSERT INTO weights (date, weight_kg) VALUES ('2026-10-01', 80)",
        ):
            connection.execute(text(statement))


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
        # Later migrations rebuilt tables that other rows point at; nothing was lost or orphaned.
        assert connection.execute(text("SELECT grams FROM food_log JOIN foods ON foods.id = food_id")).scalar() == 200
        assert connection.execute(text("SELECT weight_kg FROM weights")).scalar() == 80
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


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

    tables = tables_in(engine)
    assert "half_done" not in tables
    assert "alembic_version" not in tables  # so the next start tries again from the same point
    with engine.connect() as connection:
        assert connection.execute(text("SELECT weight_kg FROM profile")).scalar() == 80
        # A connection handed out after the failure enforces foreign keys again.
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    assert files_in(tmp_path) == ["test.db"]


def files_in(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


def tables_in(engine):
    with engine.connect() as connection:
        return {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}


def test_no_backup_is_taken_when_there_is_nothing_to_migrate(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)  # fresh database: nothing worth backing up
    migrate.upgrade(engine)  # already current
    assert files_in(tmp_path) == ["test.db"]


def test_successful_upgrade_keeps_one_pre_upgrade_copy(tmp_path):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    migrate.upgrade(engine)
    assert files_in(tmp_path) == ["test.db", "test.pre-migration.db"]


def test_failed_first_setup_leaves_no_half_built_database(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)

    def half_done(config, revision):
        config.attributes["connection"].exec_driver_sql("CREATE TABLE profile (id INTEGER)")
        raise RuntimeError("baseline broke halfway")

    monkeypatch.setattr(command, "upgrade", half_done)
    with pytest.raises(RuntimeError):
        migrate.upgrade(engine)
    assert files_in(tmp_path) == []

    monkeypatch.undo()
    migrate.upgrade(engine)  # the next start is a clean first setup, not a stamp of leftovers
    assert "alembic_version" in tables_in(engine)


def test_unfinished_upgrade_is_restored_before_trying_again(tmp_path):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    engine.dispose()
    # As if the last start crashed mid-upgrade and could not restore: the good copy is still
    # there, and the live file is half-migrated.
    migrate._copy_database(tmp_path / "test.db", tmp_path / "test.migrating.db")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE half_done (id INTEGER)")
        connection.exec_driver_sql("DELETE FROM profile")

    migrate.upgrade(engine)

    assert "half_done" not in tables_in(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT weight_kg FROM profile")).scalar() == 80
    assert files_in(tmp_path) == ["test.db", "test.pre-migration.db"]


def test_failed_restore_keeps_the_good_copy_for_the_next_start(tmp_path, monkeypatch, caplog):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    real_copy = migrate._copy_database

    def copy_that_cannot_restore(source, target):
        if source.name == "test.migrating.db":
            raise PermissionError("file in use")
        real_copy(source, target)

    def broken(config, revision):
        raise RuntimeError("migration broke")

    monkeypatch.setattr(migrate, "_copy_database", copy_that_cannot_restore)
    monkeypatch.setattr(command, "upgrade", broken)
    with caplog.at_level("CRITICAL", logger="migrate"), pytest.raises(RuntimeError, match="migration broke"):
        migrate.upgrade(engine)

    assert "restore failed too" in caplog.text
    assert "test.migrating.db" in files_in(tmp_path)
