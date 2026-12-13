import os

import uvicorn

from storage.repository import AbstractRepository, InMemoryRepository

MAX_IMPORT_BYTES = 32 * 1024 * 1024
_repository: AbstractRepository | None = None


def configure_repository(
    index_type: str = "grid",
    cell_size: float = 1.0,
    *,
    storage: str = "memory",
    database_url: str | None = None,
) -> AbstractRepository:
    global _repository
    if storage == "memory":
        _repository = InMemoryRepository(index_type=index_type, index_cell_size=cell_size)
    elif storage == "postgres":
        if not database_url or not database_url.strip():
            raise ValueError("Для STORAGE=postgres задайте DATABASE_URL")

        from psycopg2 import Error
        from storage.postgres import PostgresRepository

        repository = PostgresRepository(database_url)
        try:
            repository.check_schema()
        except Error as e:
            raise RuntimeError(
                "Не удалось открыть хранилище PostGIS. Проверьте DATABASE_URL и миграцию из docs/storage.md"
            ) from e
        _repository = repository
    else:
        raise ValueError("STORAGE должен быть memory или postgres")
    return _repository


def get_repository() -> AbstractRepository:
    if _repository is None:
        configure_repository(
            storage=os.getenv("STORAGE", "memory"),
            database_url=os.getenv("DATABASE_URL"),
            index_type=os.getenv("INDEX_TYPE", "grid"),
            cell_size=float(os.getenv("CELL_SIZE", "1.0")),
        )
    return _repository


def reset_repository(cell_size: float = 1.0, index_type: str = "grid") -> AbstractRepository:
    return configure_repository(index_type=index_type, cell_size=cell_size)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    repository: AbstractRepository | None = None,
) -> None:
    global _repository
    if repository is not None:
        _repository = repository
    uvicorn.run("api.app:app", host=host, port=port)
