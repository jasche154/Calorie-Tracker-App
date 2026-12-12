from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text

import migrate
from database import Base


def make_engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'test.db'}")


def test_migrations_build_exactly_the_schema_the_models_describe(tmp_path):
    engine = make_engine(tmp_path)
    migrate.upgrade(engine)
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    # A model change without a migration shows up here.
    assert differences == []


def test_database_from_before_migrations_is_adopted_with_its_data(tmp_path):
    engine = make_engine(tmp_path)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO profile (sex, age, height_cm, weight_kg, activity, goal, pace) "
            "VALUES ('male', 30, 180, 80, 'moderate', 'cut', 'moderate')"
        ))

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
