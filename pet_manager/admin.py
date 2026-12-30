"""Export deleted subjects for account-service restoration."""

import argparse

from sqlalchemy import select, union

from pet_manager.api.db import database_engine, load_local_env, require_database_url
from pet_manager.api.models import Account, DeletedSubject
from pet_manager.api.schema_version import check_schema_current


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["deleted-subjects"])
    parser.parse_args()
    load_local_env()
    engine = database_engine(require_database_url())
    try:
        check_schema_current(engine)
        statement = union(select(DeletedSubject.subject), select(Account.subject).where(Account.state == "deleted"))
        with engine.connect() as connection:
            subjects = sorted(connection.scalars(statement))
        for subject in subjects:
            print(subject)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
