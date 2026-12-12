import sqlite3
from contextlib import closing
from types import SimpleNamespace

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
    engine.dispose()


def files_in(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


def tables_in(engine):
    with engine.connect() as connection:
        return {row[0] for row in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}


def scalar(engine, sql):
    with engine.connect() as connection:
        return connection.execute(text(sql)).scalar()


def failing_halfway(error):
    """Stands in for a migration that changes the schema and data, then fails."""
    def upgrade(config, revision):
        connection = config.attributes["connection"]
        connection.exec_driver_sql("CREATE TABLE half_done (id INTEGER)")
        connection.exec_driver_sql("DELETE FROM profile")
        raise error
    return upgrade


# --- the normal path ---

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

    assert scalar(engine, "SELECT weight_kg FROM profile") == 80
    assert scalar(engine, "SELECT version_num FROM alembic_version") is not None
    # Rows that point at other rows survive any table rebuilds, with nothing orphaned.
    assert scalar(engine, "SELECT grams FROM food_log JOIN foods ON foods.id = food_id") == 200
    assert scalar(engine, "SELECT weight_kg FROM weights") == 80
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_can_run_on_every_start(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)
    migrate.upgrade(engine)
    assert scalar(engine, "SELECT count(*) FROM alembic_version") == 1


def test_foreign_keys_are_off_while_migrating_and_back_on_after(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    seen = {}
    real_upgrade = command.upgrade

    def spy(config, revision):
        seen["during"] = config.attributes["connection"].exec_driver_sql("PRAGMA foreign_keys").scalar()
        real_upgrade(config, revision)

    monkeypatch.setattr(command, "upgrade", spy)
    migrate.upgrade(engine)

    # Off, or a migration that rebuilds a referenced table (SQLite's way of altering) would fail.
    assert seen["during"] == 0
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        # And the driver is back to its normal behaviour: this insert needs its commit.
        connection.exec_driver_sql("INSERT INTO weights (date, weight_kg) VALUES ('2026-10-02', 81)")
    assert scalar(engine, "SELECT count(*) FROM weights") == 0


# --- when a migration fails, the database is exactly as it was ---

@pytest.mark.parametrize("error", [RuntimeError("migration broke halfway"), KeyboardInterrupt()])
def test_failed_migration_changes_nothing(tmp_path, monkeypatch, error):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    monkeypatch.setattr(command, "upgrade", failing_halfway(error))

    with pytest.raises(type(error)):
        migrate.upgrade(engine)

    tables = tables_in(engine)
    assert "half_done" not in tables  # the schema change was rolled back, not just the data
    assert "alembic_version" not in tables  # so the next start tries again from the same point
    assert scalar(engine, "SELECT weight_kg FROM profile") == 80
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1

    monkeypatch.undo()
    migrate.upgrade(engine)  # and the retry works
    assert scalar(engine, "SELECT version_num FROM alembic_version") is not None


def test_failed_first_setup_leaves_an_empty_database_that_the_next_start_sets_up(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)

    def half_done(config, revision):
        config.attributes["connection"].exec_driver_sql("CREATE TABLE profile (id INTEGER)")
        raise RuntimeError("baseline broke halfway")

    monkeypatch.setattr(command, "upgrade", half_done)
    with pytest.raises(RuntimeError, match="baseline broke halfway"):
        migrate.upgrade(engine)
    assert tables_in(engine) == set()

    monkeypatch.undo()
    migrate.upgrade(engine)  # a clean first setup, not a stamp of leftovers
    assert "alembic_version" in tables_in(engine)


def test_migration_that_orphans_rows_is_rolled_back(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)

    def orphaning(config, revision):
        config.attributes["connection"].exec_driver_sql("DELETE FROM foods")  # food_log still points at it

    monkeypatch.setattr(command, "upgrade", orphaning)
    with pytest.raises(RuntimeError, match="pointing at missing rows"):
        migrate.upgrade(engine)
    assert scalar(engine, "SELECT count(*) FROM foods") == 1


def test_rows_that_were_already_orphaned_do_not_stop_the_app(tmp_path):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    # Older versions did not enforce foreign keys, and neither do most database tools.
    with closing_raw(tmp_path) as raw:
        raw.execute("INSERT INTO food_log (date, food_id, grams) VALUES ('2026-10-02', 999, 50)")
        raw.commit()

    migrate.upgrade(engine)  # must not blame a migration for it
    migrate.upgrade(engine)  # nor fail on later starts

    assert scalar(engine, "SELECT version_num FROM alembic_version") is not None
    assert scalar(engine, "SELECT count(*) FROM food_log") == 2


def closing_raw_file(path):
    return closing(sqlite3.connect(path))


def closing_raw(tmp_path):
    return closing_raw_file(tmp_path / "test.db")


# --- the pre-upgrade copy ---

def test_no_copy_is_taken_when_there_is_nothing_to_protect(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)  # fresh database
    migrate.upgrade(engine)  # already current
    assert files_in(tmp_path) == ["test.db"]


def test_upgrading_a_database_with_data_keeps_a_copy_of_how_it_was(tmp_path):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    migrate.upgrade(engine)

    assert files_in(tmp_path) == ["test.db", "test.pre-migration.db"]
    with closing_raw_file(tmp_path / "test.pre-migration.db") as copy:
        assert copy.execute("SELECT weight_kg FROM profile").fetchone() == (80,)
        assert copy.execute("SELECT count(*) FROM sqlite_master WHERE name='alembic_version'").fetchone() == (0,)


def test_interrupted_copy_stops_the_upgrade_before_anything_changes(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)

    class Interrupted(sqlite3.Connection):
        def backup(self, target, **kwargs):
            raise OSError("disk full")

    # Only migrate's own connections are affected; SQLAlchemy keeps the real sqlite3.
    monkeypatch.setattr(migrate, "sqlite3", SimpleNamespace(connect=lambda path: sqlite3.connect(path, factory=Interrupted)))
    with pytest.raises(OSError, match="disk full"):
        migrate.upgrade(engine)

    # No file under the copy's real name, and the live database is untouched.
    assert "test.pre-migration.db" not in files_in(tmp_path)
    assert "alembic_version" not in tables_in(engine)
    assert scalar(engine, "SELECT weight_kg FROM profile") == 80


def test_two_starts_at_once_migrate_once_and_keep_the_true_pre_upgrade_copy(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)
    runs = []
    real_upgrade, real_is_behind = command.upgrade, migrate._is_behind

    def counting(config, revision):
        runs.append(revision)
        real_upgrade(config, revision)

    def another_process_wins_the_race(connection, config):
        # This process sees "behind"; before it takes the lock, another one does the whole upgrade.
        answer = real_is_behind(connection, config)
        monkeypatch.setattr(migrate, "_is_behind", real_is_behind)
        connection.rollback()
        other = make_engine(tmp_path)
        migrate.upgrade(other)
        other.dispose()
        return answer

    monkeypatch.setattr(command, "upgrade", counting)
    monkeypatch.setattr(migrate, "_is_behind", another_process_wins_the_race)
    migrate.upgrade(engine)

    assert len(runs) == 1  # the other one; this process found the work done once it held the lock
    assert scalar(engine, "SELECT count(*) FROM alembic_version") == 1
    # And it did not overwrite the copy of the database as it was before the upgrade.
    with closing_raw_file(tmp_path / "test.pre-migration.db") as copy:
        assert copy.execute("SELECT count(*) FROM sqlite_master WHERE name='alembic_version'").fetchone() == (0,)


def test_the_real_error_is_reported_when_sqlite_has_already_rolled_back(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    make_legacy_database(engine)

    def fails_after_sqlite_rolled_back(config, revision):
        config.attributes["connection"].exec_driver_sql("ROLLBACK")
        raise RuntimeError("disk full")

    monkeypatch.setattr(command, "upgrade", fails_after_sqlite_rolled_back)
    with pytest.raises(RuntimeError, match="disk full"):
        migrate.upgrade(engine)
