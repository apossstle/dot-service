from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictFloat


class PolygonUpdate(BaseModel):
    name: str | None = None
    geometry: dict | None = Field(None, description="GeoJSON Polygon, MultiPolygon или Feature")
    wkt: str | None = Field(None, description="WKT имеет приоритет над geometry")
    properties: dict | None = None


class PolygonCreate(PolygonUpdate):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"name": "Зона А", "wkt": "POLYGON ((0 0, 4 0, 4 4, 0 4, 0 0))"},
    ]})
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
    model_config = ConfigDict(json_schema_extra={"examples": [{"point": [2, 1], "include_boundary": True}]})
    point: list[FiniteFloat] = Field(min_length=2, description="Долгота и широта")
    algorithm: Literal["ray_casting", "winding_number"] = "ray_casting"
    include_boundary: bool = True


class Matches(PointQuery):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "point": [7, 7], "algorithm": "ray_casting", "include_boundary": True,
        "matching_count": 0, "matching_polygons": [],
    }]})
    matching_count: int
    matching_polygons: list[PolygonResponse]


class Operation(BaseModel):
    polygon_ids: list[str] = Field(min_length=1, examples=[["id-a", "id-b"]])


class Buffer(Operation):
    polygon_ids: list[str] = Field(min_length=1, max_length=1, examples=[["id-a"]])
    distance: Annotated[StrictFloat, Field(allow_inf_nan=False, description="В единицах координат")]


class OperationResult(Operation):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "operation": "intersection", "polygon_ids": ["id-a", "id-b"], "geometry": None, "wkt": None,
    }]})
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
    model_config = ConfigDict(json_schema_extra={"examples": [{"imported": 132, "errors": []}]})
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
