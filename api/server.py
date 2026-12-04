import json
import os
import threading
import traceback
import uuid
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlparse

from geometry import ops
from geometry.types import Point, geometry_from_geojson
from geometry.wkt import parse_wkt, to_wkt
from ingest import overpass
from ingest.geojson import import_geojson
from storage.repository import AbstractRepository, InMemoryRepository, PolygonRecord

TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")
OPERATIONS = ("union", "intersection", "difference", "buffer")
MAX_IMPORT_BYTES = 32 * 1024 * 1024
_dispatch_lock = threading.Lock()

_repository: AbstractRepository | None = None

CORS_ORIGIN = "*"
CORS_METHODS = "GET, POST, PUT, DELETE, OPTIONS"
CORS_HEADERS = "Content-Type, X-User-Id"
USER_COOKIE = "ps_uid"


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
        configure_repository()
    return _repository


def reset_repository(cell_size: float = 1.0, index_type: str = "grid") -> AbstractRepository:
    return configure_repository(index_type=index_type, cell_size=cell_size)  # alias for tests


def _send_cors(handler: BaseHTTPRequestHandler) -> None:
    handler.send_header("Access-Control-Allow-Origin", CORS_ORIGIN)
    handler.send_header("Access-Control-Allow-Methods", CORS_METHODS)
    handler.send_header("Access-Control-Allow-Headers", CORS_HEADERS)


def _json(
    handler: BaseHTTPRequestHandler,
    status: int,
    data: dict,
    *,
    user_id: str | None = None,
    set_user_cookie: bool = False,
) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if set_user_cookie and user_id:
        _set_user_cookie(handler, user_id)
    _send_cors(handler)
    handler.end_headers()
    handler.wfile.write(body)


def _read_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", 0))
    if length == 0:
        return {}
    try:
        return json.loads(handler.rfile.read(length).decode("utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"Невалидный JSON: {e}")


def _parse_cookies(handler: BaseHTTPRequestHandler) -> dict[str, str]:
    raw = handler.headers.get("Cookie")
    if not raw:
        return {}
    jar = SimpleCookie()
    jar.load(raw)
    return {key: morsel.value for key, morsel in jar.items()}


def _set_user_cookie(handler: BaseHTTPRequestHandler, user_id: str) -> None:
    cookie = SimpleCookie()
    cookie[USER_COOKIE] = user_id
    cookie[USER_COOKIE]["path"] = "/"
    cookie[USER_COOKIE]["httponly"] = True
    cookie[USER_COOKIE]["samesite"] = "Lax"
    handler.send_header("Set-Cookie", cookie.output(header="", sep="").strip())


def _resolve_user_id(handler: BaseHTTPRequestHandler, *, create: bool = False) -> tuple[str, bool]:
    header_id = handler.headers.get("X-User-Id", "").strip()
    if header_id:
        return header_id, False

    cookie_id = _parse_cookies(handler).get(USER_COOKIE, "").strip()
    if cookie_id:
        return cookie_id, False

    if create:
        return str(uuid.uuid4()), True

    raise ValueError("Заголовок 'X-User-Id' обязателен")


def _get_user_id(handler: BaseHTTPRequestHandler) -> str:
    user_id, _ = _resolve_user_id(handler, create=False)
    return user_id


def _owned_record(handler: BaseHTTPRequestHandler, polygon_id: str) -> PolygonRecord | None:
    user_id = _get_user_id(handler)
    return get_repository().get(polygon_id, owner_id=user_id)


def _parse_path(path: str) -> tuple[str, str | None]:
    parts = path.strip("/").split("/")
    if not parts or parts == [""]:
        return "", None
    rid = parts[1] if len(parts) > 1 else None
    return parts[0], rid or None


def _render(template: str, **kwargs) -> str:
    with open(os.path.join(TEMPLATES_DIR, template), encoding="utf-8") as f:
        content = f.read()
    for key, val in kwargs.items():
        content = content.replace("{" + key + "}", str(val))
    return content


def _parse_geometry(body: dict):
    if body.get("wkt"):
        return parse_wkt(body["wkt"])
    if body.get("geometry"):
        return geometry_from_geojson(body["geometry"])
    raise ValueError("Нужно поле geometry или wkt")


def _record_payload(record_dict: dict, geometry) -> dict:
    record_dict["wkt"] = to_wkt(geometry)
    return record_dict


def handle_root(handler: BaseHTTPRequestHandler) -> None:
    html = _render("index.html", polygon_count="—")
    body = html.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    _send_cors(handler)
    handler.end_headers()
    handler.wfile.write(body)


def handle_options(handler: BaseHTTPRequestHandler) -> None:
    handler.send_response(204)
    _send_cors(handler)
    handler.end_headers()


def handle_health(handler: BaseHTTPRequestHandler) -> None:
    _json(handler, 200, {"status": "ok", "polygon_count": get_repository().count()})


def handle_stats(handler: BaseHTTPRequestHandler) -> None:
    user_id = _get_user_id(handler)
    repo = get_repository()
    _json(handler, 200, {
        "polygon_count": repo.count_by_owner(user_id),
        "index": repo.index_stats(),
    })


def handle_list(handler: BaseHTTPRequestHandler) -> None:
    user_id = _get_user_id(handler)
    records = get_repository().list_by_owner(user_id)
    _json(handler, 200, {
        "count": len(records),
        "polygons": [_record_payload(r.to_dict(), r.geometry) for r in records],
    })


def handle_create(handler: BaseHTTPRequestHandler) -> None:
    user_id, is_new = _resolve_user_id(handler, create=True)
    body = _read_body(handler)
    name = body.get("name", "")
    if not name:
        raise ValueError("Поле 'name' обязательно")
    geometry = _parse_geometry(body)
    record = get_repository().create(
        name=name,
        geometry=geometry,
        owner_id=user_id,
        properties=body.get("properties") or {},
    )
    _json(
        handler,
        201,
        _record_payload(record.to_dict(), record.geometry),
        user_id=user_id,
        set_user_cookie=is_new,
    )


def handle_import(handler: BaseHTTPRequestHandler, format_values: list[str]) -> None:
    if format_values not in (["geojson"], ["overpass"]):
        raise ValueError("format должен быть geojson или overpass")

    length = int(handler.headers.get("Content-Length", 0))
    if length <= 0:
        raise ValueError("Тело запроса обязательно")
    if length > MAX_IMPORT_BYTES:
        _json(handler, 413, {"error": "Размер запроса превышает 32 МиБ"})
        return

    user_id, is_new = _resolve_user_id(handler, create=True)
    data = _read_body(handler)
    if format_values == ["overpass"]:
        if not isinstance(data, dict):
            raise ValueError("Тело запроса должно быть JSON-объектом")
        try:
            data = overpass.to_feature_collection(overpass.fetch(data.get("query")))
        except overpass.OverpassError as e:
            _json(handler, 502, {"error": str(e)})
            return

    with _dispatch_lock:
        report = import_geojson(data, get_repository(), user_id)
    _json(handler, 200, report, user_id=user_id, set_user_cookie=is_new)


def handle_get(handler: BaseHTTPRequestHandler, polygon_id: str) -> None:
    record = _owned_record(handler, polygon_id)
    if record is None:
        _json(handler, 404, {"error": f"Полигон '{polygon_id}' не найден"})
        return
    _json(handler, 200, _record_payload(record.to_dict(), record.geometry))


def handle_update(handler: BaseHTTPRequestHandler, polygon_id: str) -> None:
    user_id = _get_user_id(handler)
    repo = get_repository()
    if repo.get(polygon_id, owner_id=user_id) is None:
        _json(handler, 404, {"error": f"Полигон '{polygon_id}' не найден"})
        return
    body = _read_body(handler)
    geometry = None
    if body.get("wkt") or body.get("geometry"):
        geometry = _parse_geometry(body)
    updated = repo.update(
        polygon_id=polygon_id,
        name=body.get("name"),
        geometry=geometry,
        properties=body.get("properties"),
        owner_id=user_id,
    )
    if updated is None:
        _json(handler, 404, {"error": f"Полигон '{polygon_id}' не найден"})
        return
    _json(handler, 200, _record_payload(updated.to_dict(), updated.geometry))


def handle_delete(handler: BaseHTTPRequestHandler, polygon_id: str) -> None:
    user_id = _get_user_id(handler)
    if not get_repository().delete(polygon_id, owner_id=user_id):
        _json(handler, 404, {"error": f"Полигон '{polygon_id}' не найден"})
        return
    _json(handler, 200, {"message": f"Полигон '{polygon_id}' удалён"})


def handle_pip(handler: BaseHTTPRequestHandler) -> None:
    user_id = _get_user_id(handler)
    body = _read_body(handler)
    raw_point = body.get("point")
    if not raw_point or len(raw_point) < 2:
        raise ValueError("Поле 'point' обязательно: [x, y]")
    algorithm = body.get("algorithm", "ray_casting")
    if algorithm not in ("ray_casting", "winding_number"):
        raise ValueError("algorithm: 'ray_casting' или 'winding_number'")
    point = Point.from_list(raw_point)
    include = body.get("include_boundary", True)
    records = get_repository().find_containing_point(point, user_id, algorithm, include)
    _json(handler, 200, {
        "point": raw_point,
        "algorithm": algorithm,
        "include_boundary": include,
        "matching_count": len(records),
        "matching_polygons": [_record_payload(r.to_dict(), r.geometry) for r in records],
    })


def handle_operation(handler: BaseHTTPRequestHandler, operation: str) -> None:
    user_id = _get_user_id(handler)
    body = _read_body(handler)
    ids = body.get("polygon_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(pid, str) for pid in ids):
        raise ValueError("Поле 'polygon_ids' обязательно: список id полигонов")

    geometries = []
    for pid in ids:
        record = get_repository().get(pid, owner_id=user_id)
        if record is None:
            _json(handler, 404, {"error": f"Полигон '{pid}' не найден"})
            return
        geometries.append(record.geometry)

    if operation == "union":
        result = ops.union(geometries)
    elif operation == "intersection":
        result = ops.intersection(geometries)
    elif operation == "difference":
        result = ops.difference(geometries[0], geometries[1:])
    else:
        if len(geometries) != 1:
            raise ValueError("Для buffer нужен ровно один полигон")
        result = ops.buffer(geometries[0], body.get("distance"))

    _json(handler, 200, {
        "operation": operation,
        "polygon_ids": ids,
        "geometry": result.to_geojson() if result else None,
        "wkt": to_wkt(result) if result else None,
    })


class PolygonServiceHandler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _dispatch(self) -> None:
        url = urlparse(self.path)
        path = url.path
        method = self.command

        if method == "OPTIONS":
            return handle_options(self)
        if method == "GET" and path == "/":
            return handle_root(self)
        if method == "GET" and path == "/health":
            return handle_health(self)
        if method == "GET" and path == "/stats":
            return handle_stats(self)
        if method == "POST" and path == "/query/point-in-polygon":
            return handle_pip(self)
        if method == "POST" and path == "/import":
            formats = parse_qs(url.query, keep_blank_values=True).get("format", ["geojson"])
            return handle_import(self, formats)
        if method == "POST" and path.startswith("/operations/"):
            operation = path[len("/operations/"):]
            if operation in OPERATIONS:
                return handle_operation(self, operation)

        resource, rid = _parse_path(path)
        if resource == "polygons":
            if method == "GET" and rid is None:
                return handle_list(self)
            if method == "POST" and rid is None:
                return handle_create(self)
            if method == "GET" and rid:
                return handle_get(self, rid)
            if method == "PUT" and rid:
                return handle_update(self, rid)
            if method == "DELETE" and rid:
                return handle_delete(self, rid)

        _json(self, 404, {"error": f"Маршрут не найден: {method} {path}"})

    def _handle(self) -> None:
        try:
            importing = self.command == "POST" and urlparse(self.path).path == "/import"
            with nullcontext() if importing else _dispatch_lock:
                self._dispatch()
        except ValueError as e:
            _json(self, 400, {"error": str(e)})
        except Exception:
            print(f"[ERROR]\n{traceback.format_exc()}")
            _json(self, 500, {"error": "Внутренняя ошибка сервера"})

    do_GET = do_POST = do_PUT = do_DELETE = do_OPTIONS = _handle


def run_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    repository: AbstractRepository | None = None,
) -> None:
    global _repository
    if repository is not None:
        _repository = repository
    elif _repository is None:
        configure_repository()
    server = ThreadingHTTPServer((host, port), PolygonServiceHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
