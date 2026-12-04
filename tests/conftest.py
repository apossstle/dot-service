import os
from contextlib import closing
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storage_test_support import postgres_test_schema


@pytest.fixture
def postgres_repository():
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL не задан")

    psycopg2 = pytest.importorskip("psycopg2")
    try:
        with closing(psycopg2.connect(database_url, connect_timeout=5)):
            pass
    except psycopg2.OperationalError:
        if os.environ.get("TEST_STORAGE") == "postgres":
            raise
        pytest.skip("Тестовая база PostgreSQL недоступна")

    from storage.postgres import PostgresRepository

    with postgres_test_schema(database_url) as test_url:
        yield PostgresRepository(test_url), test_url
