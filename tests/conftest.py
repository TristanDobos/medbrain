import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.config import settings
from app.db import Base
from app.views import create_views


@pytest.fixture
def make_database():
    """Return a factory for empty databases, each in its own temporary schema."""
    admin = create_engine(settings.database_url)
    created = []

    def factory() -> sessionmaker:
        schema = f"test_{uuid.uuid4().hex}"
        with admin.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
        engine = create_engine(
            settings.database_url,
            connect_args={"options": f"-c timezone=utc -c search_path={schema}"},
        )
        created.append((schema, engine))
        Base.metadata.create_all(engine)
        create_views(engine)
        return sessionmaker(bind=engine, expire_on_commit=False)

    yield factory

    for schema, engine in created:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    admin.dispose()
