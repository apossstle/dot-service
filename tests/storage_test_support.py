import os
import uuid
from contextlib import closing, contextmanager
from pathlib import Path


MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "001_create_polygons.sql"


def test_storage_mode() -> str:
    return os.environ.get("TEST_STORAGE", "memory")


@contextmanager
def postgres_test_schema(database_url: str):
    from psycopg2 import connect, sql
    from psycopg2.extensions import make_dsn

    schema = f"polygon_test_{uuid.uuid4().hex}"
    schema_name = sql.Identifier(schema)

    with closing(connect(database_url, connect_timeout=5)) as admin:
        with admin, admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE SCHEMA {}").format(schema_name))

        try:
            test_url = make_dsn(database_url, options=f"-c search_path={schema},public")
            with closing(connect(test_url, connect_timeout=5)) as connection:
                connection.autocommit = True
                with connection.cursor() as cursor:
                    cursor.execute(MIGRATION.read_text(encoding="utf-8"))
            yield test_url
        finally:
            with admin, admin.cursor() as cursor:
                cursor.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema_name))


def configure_test_repository(test_case):
    from api.server import configure_repository

    storage = test_storage_mode()
    if storage == "memory":
        return configure_repository()

    if storage != "postgres":
        raise RuntimeError("TEST_STORAGE должен быть memory или postgres")
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        raise RuntimeError("Для TEST_STORAGE=postgres задайте TEST_DATABASE_URL")

    schema = postgres_test_schema(database_url)
    test_url = schema.__enter__()
    test_case.addCleanup(schema.__exit__, None, None, None)
    return configure_repository(storage="postgres", database_url=test_url)
