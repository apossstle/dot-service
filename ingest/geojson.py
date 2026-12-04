import json
from math import isfinite

from geometry.types import MultiPolygon, geometry_from_geojson
from storage.repository import AbstractRepository, PolygonInput


def _check_json(value) -> None:
    if isinstance(value, str):
        value.encode("utf-8")
        if "\0" in value:
            raise ValueError("Строки не должны содержать нулевой символ")
    elif isinstance(value, (list, dict)):
        children = value if isinstance(value, list) else (*value, *value.values())
        for child in children:
            _check_json(child)
    elif isinstance(value, float) and not isfinite(value):
        raise ValueError("Свойства должны содержать конечные числа")


def _parse_feature(feature: dict, index: int) -> PolygonInput:
    if not isinstance(feature, dict) or feature.get("type") != "Feature":
        raise ValueError("Ожидается объект Feature")

    properties = feature.get("properties")
    if properties is None:
        properties = {}
    if not isinstance(properties, dict):
        raise ValueError("properties должен быть объектом или null")
    _check_json(properties)

    source = feature.get("geometry")
    if not isinstance(source, dict) or source.get("type") not in ("Polygon", "MultiPolygon"):
        raise ValueError("Поддерживаются только Polygon и MultiPolygon")

    try:
        geometry = geometry_from_geojson(source)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as e:
        raise ValueError("Некорректные координаты полигона") from e

    polygons = geometry.polygons if isinstance(geometry, MultiPolygon) else [geometry]
    for polygon in polygons:
        for ring in (polygon.exterior, *polygon.holes):
            if any(not isfinite(point.x) or not isfinite(point.y) for point in ring.points):
                raise ValueError("Координаты должны быть конечными числами")

    name = properties.get("name")
    if not isinstance(name, str) or not name.strip():
        name = f"Полигон {index + 1}"
    return name, geometry, properties


def import_geojson(
    payload: dict, repository: AbstractRepository, owner_id: str,
) -> dict:
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
        raise ValueError("Ожидается GeoJSON FeatureCollection")
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("Поле features должно быть массивом")

    polygons = []
    errors = []
    for index, feature in enumerate(features):
        try:
            polygons.append(_parse_feature(feature, index))
        except (ValueError, RecursionError) as e:
            errors.append({"index": index, "error": str(e)})
    imported = repository.create_many(owner_id, polygons) if polygons else 0
    return {"imported": imported, "errors": errors}


def read_geojson(path) -> dict:
    with open(path, encoding="utf-8-sig") as file:
        return json.load(file)
