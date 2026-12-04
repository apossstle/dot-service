import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone

from geometry.types import Point, Geometry
from geometry.algorithms import geometry_contains, PointLocation
from geometry.spatial_index import SpatialIndex
from geometry.index import GridIndex
from geometry.rtree_index import RTreeIndex


PolygonInput = tuple[str, Geometry, dict]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _build_index(index_type: str, cell_size: float) -> SpatialIndex:
    if index_type == "rtree":
        return RTreeIndex()
    if index_type == "grid":
        return GridIndex(cell_size=cell_size)
    raise ValueError(f"Неизвестный тип индекса: '{index_type}'. Доступны: 'grid', 'rtree'")


@dataclass
class PolygonRecord:
    id: str
    name: str
    geometry: Geometry
    owner_id: str
    properties: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "owner_id": self.owner_id,
            "geometry": self.geometry.to_geojson(),
            "properties": self.properties,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


def _record_order(record: PolygonRecord) -> tuple[datetime, str]:
    return record.created_at, record.id


class AbstractRepository(ABC):

    @abstractmethod
    def create(
        self, name: str, geometry: Geometry, owner_id: str, properties: dict | None = None,
    ) -> PolygonRecord: ...

    @abstractmethod
    def create_many(self, owner_id: str, polygons: list[PolygonInput]) -> int: ...

    @abstractmethod
    def get(self, polygon_id: str, *, owner_id: str | None = None) -> PolygonRecord | None: ...

    @abstractmethod
    def list_all(self) -> list[PolygonRecord]: ...

    @abstractmethod
    def list_by_owner(self, owner_id: str) -> list[PolygonRecord]: ...

    @abstractmethod
    def count_by_owner(self, owner_id: str) -> int: ...

    @abstractmethod
    def update(
        self,
        polygon_id: str,
        name: str | None = None,
        geometry: Geometry | None = None,
        properties: dict | None = None,
        *,
        owner_id: str | None = None,
    ) -> PolygonRecord | None: ...

    @abstractmethod
    def delete(self, polygon_id: str, *, owner_id: str | None = None) -> bool: ...

    @abstractmethod
    def find_containing_point(
        self,
        point: Point,
        owner_id: str,
        algorithm: str = "ray_casting",
        include_boundary: bool = True,
    ) -> list[PolygonRecord]: ...

    @abstractmethod
    def count(self) -> int: ...

    @abstractmethod
    def index_stats(self) -> dict: ...


class InMemoryRepository(AbstractRepository):

    def __init__(self, index_type: str = "grid", index_cell_size: float = 1.0):
        self._store: dict[str, PolygonRecord] = {}
        self._index: SpatialIndex = _build_index(index_type, index_cell_size)

    def create(
        self,
        name: str,
        geometry: Geometry,
        owner_id: str,
        properties: dict | None = None,
    ) -> PolygonRecord:
        record = PolygonRecord(
            id=str(uuid.uuid4()),
            name=name,
            geometry=geometry,
            owner_id=owner_id,
            properties=properties or {},
        )
        self._store[record.id] = record
        self._index.add(record.id, geometry)
        return record

    def create_many(self, owner_id: str, polygons: list[PolygonInput]) -> int:
        records = [
            PolygonRecord(
                id=str(uuid.uuid4()), name=name, geometry=geometry,
                owner_id=owner_id, properties=properties,
            )
            for name, geometry, properties in polygons
        ]
        added_ids = []
        try:
            for record in records:
                added_ids.append(record.id)
                self._index.add(record.id, record.geometry)
        except Exception:
            for polygon_id in reversed(added_ids):
                self._index.remove(polygon_id)
            raise
        self._store.update((record.id, record) for record in records)
        return len(records)

    def get(self, polygon_id: str, *, owner_id: str | None = None) -> PolygonRecord | None:
        record = self._store.get(polygon_id)
        if record is None or (owner_id is not None and record.owner_id != owner_id):
            return None
        return record

    def list_all(self) -> list[PolygonRecord]:
        return sorted(self._store.values(), key=_record_order)

    def list_by_owner(self, owner_id: str) -> list[PolygonRecord]:
        return sorted(
            (record for record in self._store.values() if record.owner_id == owner_id),
            key=_record_order,
        )

    def count_by_owner(self, owner_id: str) -> int:
        return sum(1 for record in self._store.values() if record.owner_id == owner_id)

    def update(
        self,
        polygon_id: str,
        name: str | None = None,
        geometry: Geometry | None = None,
        properties: dict | None = None,
        *,
        owner_id: str | None = None,
    ) -> PolygonRecord | None:
        record = self.get(polygon_id, owner_id=owner_id)
        if record is None:
            return None

        if name is not None:
            record.name = name
        if properties is not None:
            record.properties = properties
        if geometry is not None:
            record.geometry = geometry
            self._index.update(polygon_id, geometry)

        record.updated_at = _now()
        return record

    def delete(self, polygon_id: str, *, owner_id: str | None = None) -> bool:
        if self.get(polygon_id, owner_id=owner_id) is None:
            return False
        del self._store[polygon_id]
        self._index.remove(polygon_id)
        return True

    def find_containing_point(
        self,
        point: Point,
        owner_id: str,
        algorithm: str = "ray_casting",
        include_boundary: bool = True,
    ) -> list[PolygonRecord]:
        result = []
        for pid in self._index.candidates(point):
            record = self._store.get(pid)
            if record is None or record.owner_id != owner_id:
                continue
            loc = geometry_contains(point, record.geometry, algorithm)
            if loc == PointLocation.INSIDE or (loc == PointLocation.ON_BOUNDARY and include_boundary):
                result.append(record)
        return sorted(result, key=_record_order)

    def count(self) -> int:
        return len(self._store)

    def index_stats(self) -> dict:
        return self._index.stats()


PolygonRepository = InMemoryRepository
