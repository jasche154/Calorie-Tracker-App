"""Alembic environment. The app passes its own connection (migrate.upgrade);
the command line falls back to the app's DATABASE_URL."""
from alembic import context

import models  # noqa: F401  (registers tables on Base.metadata)
from database import Base, engine

target_metadata = Base.metadata


def run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # SQLite cannot ALTER most things in place; batch mode rebuilds the table instead.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


passed_in = context.config.attributes.get("connection")
if passed_in is not None:
    run(passed_in)
else:
    with engine.connect() as connection:
        run(connection)
        connection.commit()
