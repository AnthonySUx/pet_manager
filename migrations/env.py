from alembic import context

from pet_manager.api.db import database_engine, load_local_env, require_database_url
from pet_manager.api.models import Base


def run_online(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run_online(connection)
else:
    load_local_env()
    url = require_database_url()
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        engine = database_engine(url)
        try:
            with engine.connect() as connection:
                run_online(connection)
        finally:
            engine.dispose()
