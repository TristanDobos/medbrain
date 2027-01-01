"""Create any missing tables and refresh the views. Run from the project root: python -m scripts.create_tables

Existing tables are left as they are; changes to their columns are not applied.
"""

from sqlalchemy import inspect

from app import models  # noqa: F401  (registers the tables on Base)
from app.db import Base, engine
from app.views import create_views


def main() -> None:
    Base.metadata.create_all(engine)
    create_views(engine)
    print("Tables:", ", ".join(sorted(inspect(engine).get_table_names())))


if __name__ == "__main__":
    main()
