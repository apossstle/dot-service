import uuid
from contextlib import closing, contextmanager
from datetime import timezone

import psycopg2
import shapely
from psycopg2 import sql
from psycopg2.extras import Json, execute_values

from geometry.algorithms import PointLocation, geometry_contains
from geometry.ops import to_shapely
from geometry.types import Geometry, Point, geometry_from_geojson

from .repository import AbstractRepository, PolygonInput, PolygonRecord


_RECORD_FIELDS = """
    id, name, ST_AsBinary(geometry), owner_id, properties, created_at, updated_at
"""
_OWNER_CONDITION = "(%(owner)s::text IS NULL OR owner_id = %(owner)s)"


def _to_wkb(geometry: Geometry) -> bytes:
    return shapely.to_wkb(to_shapely(geometry))


def _to_record(row: tuple) -> PolygonRecord:
    polygon_id, name, wkb, owner_id, properties, created_at, updated_at = row
    geometry = shapely.from_wkb(bytes(wkb))
    return PolygonRecord(
        id=polygon_id,
        name=name,
        geometry=geometry_from_geojson(geometry.__geo_interface__),
        owner_id=owner_id,
        properties=properties,
        created_at=created_at.astimezone(timezone.utc),
        updated_at=updated_at.astimezone(timezone.utc),
    )


class PostgresRepository(AbstractRepository):

    def __init__(self, database_url: str):
        self._database_url = database_url

    @contextmanager
    def _cursor(self):
        with closing(psycopg2.connect(self._database_url, connect_timeout=5)) as connection:
            with connection, connection.cursor() as cursor:
                yield cursor

    def check_schema(self) -> None:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_RECORD_FIELDS}, is_valid FROM polygons LIMIT 0")

    def create(
        self,
        name: str,
        geometry: Geometry,
        owner_id: str,
        properties: dict | None = None,
    ) -> PolygonRecord:
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                INSERT INTO polygons (id, name, geometry, owner_id, properties)
                VALUES (%s, %s, ST_GeomFromWKB(%s, 4326), %s, %s)
                RETURNING {_RECORD_FIELDS}
                """,
                (str(uuid.uuid4()), name, _to_wkb(geometry), owner_id, Json(properties or {})),
            )
            return _to_record(cursor.fetchone())

    def create_many(self, owner_id: str, polygons: list[PolygonInput]) -> int:
        rows = [
            (str(uuid.uuid4()), name, _to_wkb(geometry), owner_id, Json(properties))
            for name, geometry, properties in polygons
        ]
        with self._cursor() as cursor:
            execute_values(
                cursor,
                "INSERT INTO polygons (id, name, geometry, owner_id, properties) VALUES %s",
                rows,
                template="(%s, %s, ST_GeomFromWKB(%s, 4326), %s, %s)",
                page_size=500,
            )
        return len(rows)

    def get(self, polygon_id: str, *, owner_id: str | None = None) -> PolygonRecord | None:
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT {_RECORD_FIELDS} FROM polygons WHERE id = %(id)s AND {_OWNER_CONDITION}",
                {"id": polygon_id, "owner": owner_id},
            )
            row = cursor.fetchone()
            return _to_record(row) if row is not None else None

    def list_all(self) -> list[PolygonRecord]:
        with self._cursor() as cursor:
            cursor.execute(f"SELECT {_RECORD_FIELDS} FROM polygons ORDER BY created_at, id")
            return [_to_record(row) for row in cursor]

    def list_by_owner(self, owner_id: str) -> list[PolygonRecord]:
        with self._cursor() as cursor:
            cursor.execute(
                f"SELECT {_RECORD_FIELDS} FROM polygons WHERE owner_id = %s ORDER BY created_at, id",
                (owner_id,),
            )
            return [_to_record(row) for row in cursor]

    def count_by_owner(self, owner_id: str) -> int:
        with self._cursor() as cursor:
            cursor.execute("SELECT count(*) FROM polygons WHERE owner_id = %s", (owner_id,))
            return cursor.fetchone()[0]

    def update(
        self,
        polygon_id: str,
        name: str | None = None,
        geometry: Geometry | None = None,
        properties: dict | None = None,
        *,
        owner_id: str | None = None,
    ) -> PolygonRecord | None:
        with self._cursor() as cursor:
            cursor.execute(
                f"""
                UPDATE polygons
                SET name = COALESCE(%(name)s, name),
                    geometry = COALESCE(ST_GeomFromWKB(%(wkb)s, 4326), geometry),
                    properties = COALESCE(%(properties)s, properties),
                    updated_at = now()
                WHERE id = %(id)s AND {_OWNER_CONDITION}
                RETURNING {_RECORD_FIELDS}
                """,
                {
                    "id": polygon_id,
                    "owner": owner_id,
                    "name": name,
                    "wkb": _to_wkb(geometry) if geometry is not None else None,
                    "properties": Json(properties) if properties is not None else None,
                },
            )
            row = cursor.fetchone()
            return _to_record(row) if row is not None else None

    def delete(self, polygon_id: str, *, owner_id: str | None = None) -> bool:
        with self._cursor() as cursor:
            cursor.execute(
                f"DELETE FROM polygons WHERE id = %(id)s AND {_OWNER_CONDITION}",
                {"id": polygon_id, "owner": owner_id},
            )
            return cursor.rowcount == 1

    def find_containing_point(
        self,
        point: Point,
        owner_id: str,
        algorithm: str = "ray_casting",
        include_boundary: bool = True,
    ) -> list[PolygonRecord]:
        predicate = sql.SQL("ST_Covers" if include_boundary else "ST_Contains")
        query = sql.SQL(
            """
            SELECT {fields}, is_valid
            FROM polygons
            CROSS JOIN (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS point) AS query
            WHERE owner_id = %s AND geometry && query.point
                AND CASE WHEN is_valid THEN {predicate}(geometry, query.point) ELSE true END
            ORDER BY created_at, id
            """
        ).format(fields=sql.SQL(_RECORD_FIELDS), predicate=predicate)

        records = []
        with self._cursor() as cursor:
            cursor.execute(query, (point.x, point.y, owner_id))
            for row in cursor:
                record = _to_record(row[:-1])
                if row[-1]:
                    records.append(record)
                    continue
                location = geometry_contains(point, record.geometry, algorithm)
                if location == PointLocation.INSIDE or (location == PointLocation.ON_BOUNDARY and include_boundary):
                    records.append(record)
        return records

    def count(self) -> int:
        with self._cursor() as cursor:
            cursor.execute("SELECT count(*) FROM polygons")
            return cursor.fetchone()[0]

    def index_stats(self) -> dict:
        return {"type": "PostGIS GiST", "polygon_count": self.count()}
