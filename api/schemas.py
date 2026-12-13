from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, FiniteFloat, StrictFloat


class PolygonUpdate(BaseModel):
    name: str | None = None
    geometry: dict | None = Field(None, description="GeoJSON Polygon, MultiPolygon или Feature")
    wkt: str | None = Field(None, description="WKT имеет приоритет над geometry")
    properties: dict | None = None


class PolygonCreate(PolygonUpdate):
    name: str = Field(min_length=1)


class PolygonResponse(BaseModel):
    id: str
    name: str
    owner_id: str
    geometry: dict
    wkt: str
    properties: dict
    created_at: datetime
    updated_at: datetime


class PolygonList(BaseModel):
    count: int
    polygons: list[PolygonResponse]


class PointQuery(BaseModel):
    point: list[FiniteFloat] = Field(min_length=2, description="Долгота и широта")
    algorithm: Literal["ray_casting", "winding_number"] = "ray_casting"
    include_boundary: bool = True


class Matches(PointQuery):
    matching_count: int
    matching_polygons: list[PolygonResponse]


class Operation(BaseModel):
    polygon_ids: list[str] = Field(min_length=1)


class Buffer(Operation):
    distance: Annotated[StrictFloat, Field(allow_inf_nan=False, description="В единицах координат")]


class OperationResult(Operation):
    operation: str
    geometry: dict | None
    wkt: str | None


class FeatureCollection(BaseModel):
    type: Literal["FeatureCollection"]
    features: list


class OverpassQuery(BaseModel):
    query: str


class ImportErrorItem(BaseModel):
    index: int
    error: str


class ImportReport(BaseModel):
    imported: int
    errors: list[ImportErrorItem]


class Stats(BaseModel):
    polygon_count: int
    index: dict


class Health(BaseModel):
    status: str
    polygon_count: int


class Error(BaseModel):
    error: str
