from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine

from pet_manager.api.db import PROJECT_ROOT


def alembic_config() -> Config:
    return Config(str(PROJECT_ROOT / "alembic.ini"))


def check_schema_current(engine: Engine) -> None:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_heads()
    if current != (head,):
        raise RuntimeError(
            f"Database migration revision is {current or 'base'}, expected {head}. "
            "Run `alembic upgrade head` from the project directory before starting the API."
        )
