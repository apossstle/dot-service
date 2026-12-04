import json
import urllib.parse
import urllib.request
from http.client import HTTPException


OVERPASS_URL = "https://overpass-api.de/api/interpreter"
MOSCOW_QUERY = '''
[out:json][timeout:25];
area["ISO3166-2"="RU-MOW"][admin_level=4]->.m;
rel(area.m)["boundary"="administrative"]["admin_level"="8"];
out geom;
'''.strip()
MAX_OVERPASS_BYTES = 32 * 1024 * 1024


class OverpassError(Exception):
    pass


def fetch(query: str, url: str = OVERPASS_URL, timeout: float = 45) -> dict:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Поле query должно содержать запрос Overpass QL")

    body = urllib.parse.urlencode({"data": query}).encode("ascii")
    request = urllib.request.Request(
        url, data=body,
        headers={
            "User-Agent": "dot-service/1.0",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_OVERPASS_BYTES + 1)
        if len(raw) > MAX_OVERPASS_BYTES:
            raise OverpassError("Ответ Overpass слишком большой")
        data = json.loads(raw)
    except (OSError, HTTPException, ValueError) as e:
        raise OverpassError("Не удалось получить ответ от Overpass") from e

    if not isinstance(data, dict) or not isinstance(data.get("elements"), list):
        raise OverpassError("Overpass вернул некорректный ответ")
    if data.get("remark"):
        raise OverpassError("Overpass не смог выполнить запрос")
    return data


def stitch_rings(ways: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    pending = [list(w) for w in ways if len(w) >= 2]
    rings = []
    while pending:
        ring = pending.pop()
        while ring[0] != ring[-1]:
            for i, w in enumerate(pending):
                if w[0] == ring[-1]:
                    ring.extend(w[1:])
                elif w[-1] == ring[-1]:
                    ring.extend(reversed(w[:-1]))
                elif w[-1] == ring[0]:
                    ring[:0] = w[:-1]
                elif w[0] == ring[0]:
                    ring[:0] = list(reversed(w[1:]))
                else:
                    continue
                pending.pop(i)
                break
            else:
                break
        if ring[0] == ring[-1] and len(ring) >= 4:
            rings.append(ring)
    return rings


def point_in_ring(x: float, y: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def relation_to_geometry(rel: dict) -> dict | None:
    outer, inner = [], []
    for m in rel.get("members", []):
        if m.get("type") != "way" or "geometry" not in m:
            continue
        coords = [(p["lon"], p["lat"]) for p in m["geometry"]]
        (inner if m.get("role") == "inner" else outer).append(coords)
    outers = stitch_rings(outer)
    if not outers:
        return None
    polygons = [[o] for o in outers]
    for hole in stitch_rings(inner):
        hx, hy = hole[0]
        for poly in polygons:
            if point_in_ring(hx, hy, poly[0]):
                poly.append(hole)
                break
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def _way_to_geometry(element: dict) -> dict | None:
    ring = [(point["lon"], point["lat"]) for point in element.get("geometry", [])]
    if len(ring) < 4 or ring[0] != ring[-1]:
        return None
    return {"type": "Polygon", "coordinates": [ring]}


def to_feature_collection(data: dict, *, relations_only: bool = False) -> dict:
    features = []
    for element in data["elements"]:
        if not isinstance(element, dict):
            continue
        kind = element.get("type")
        if kind == "relation":
            convert = relation_to_geometry
        elif kind == "way" and not relations_only:
            convert = _way_to_geometry
        else:
            continue

        try:
            geometry = convert(element)
        except (AttributeError, KeyError, TypeError, ValueError):
            geometry = None
        tags = element.get("tags")
        properties = {"osm_id": element.get("id"), "name": tags.get("name", "") if isinstance(tags, dict) else ""}
        if geometry is None and relations_only:
            continue
        features.append({"type": "Feature", "properties": properties, "geometry": geometry})
    return {"type": "FeatureCollection", "features": features}
