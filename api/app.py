import math
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from geometry import ops
from geometry.types import Point, geometry_from_geojson
from geometry.wkt import parse_wkt, to_wkt
from ingest import overpass
from ingest.geojson import import_geojson
from storage.repository import PolygonRecord

from . import schemas
from .server import MAX_IMPORT_BYTES, get_repository


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_repository()
    yield


app = FastAPI(
    title="Polygon Service",
    lifespan=lifespan,
    description="Создайте полигон и используйте его id в операциях. Для своих данных передавайте "
                "X-User-Id или cookie ps_uid. При первом создании или импорте сервер выдаёт cookie.",
    responses={400: {"model": schemas.Error, "description": "Ошибка запроса или отсутствует X-User-Id"}},
)


def openapi_schema():
    if app.openapi_schema is None:
        schema = get_openapi(
            title=app.title, version=app.version, description=app.description, routes=app.routes,
        )
        for path in schema["paths"].values():
            for operation in path.values():
                operation["responses"].pop("422", None)
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = openapi_schema
missing_response = {404: {"model": schemas.Error, "description": "Полигон отсутствует у пользователя"}}
lock = threading.Lock()
template = Path(__file__).parent / "templates" / "index.html"
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-User-Id"],
)


@app.middleware("http")
async def normalize_request(request: Request, call_next):
    if request.scope["path"] != "/":
        request.scope["path"] = request.scope["path"].rstrip("/") or "/"
    if request.method == "POST" and request.url.path == "/import":
        length = request.headers.get("content-length", "")
        if not length.isdecimal() or int(length) == 0:
            return JSONResponse({"error": "Укажите размер тела запроса"}, status_code=400)
        if int(length) > MAX_IMPORT_BYTES:
            return JSONResponse({"error": "Размер запроса превышает 32 МиБ"}, status_code=413)
    return await call_next(request)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    status = 404 if exc.status_code == 405 else exc.status_code
    detail = exc.detail
    if exc.status_code == 405:
        detail = f"Маршрут не найден: {request.method} {request.url.path}"
    return JSONResponse({"error": detail}, status_code=status)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    first = exc.errors()[0]
    field = ".".join(map(str, first["loc"][1:])) or "body"
    return JSONResponse({"error": f"{field}: {first['msg']}"}, status_code=400)


@app.exception_handler(ValueError)
async def bad_request(request: Request, exc: ValueError):
    return JSONResponse({"error": str(exc)}, status_code=400)


def identity(
    x_user_id: Annotated[str | None, Header()] = None,
    ps_uid: Annotated[str | None, Cookie()] = None,
) -> str:
    return (x_user_id or "").strip() or (ps_uid or "").strip()


def require_owner(user: Annotated[str, Depends(identity)]) -> str:
    if not user:
        raise ValueError("Заголовок 'X-User-Id' обязателен")
    return user


def create_owner(response: Response, user: Annotated[str, Depends(identity)]) -> str:
    if user:
        return user
    user = str(uuid.uuid4())
    response.set_cookie("ps_uid", user, httponly=True, samesite="lax")
    return user


Owner = Annotated[str, Depends(require_owner)]
NewOwner = Annotated[str, Depends(create_owner)]


def parse_geometry(body: schemas.PolygonUpdate):
    try:
        if body.wkt:
            geometry = parse_wkt(body.wkt)
        elif body.geometry:
            geometry = geometry_from_geojson(body.geometry)
        else:
            raise ValueError("Нужно поле geometry или wkt")
        geometry.bounding_box()
        parts = getattr(geometry, "polygons", [geometry])
        for part in parts:
            for ring in (part.exterior, *part.holes):
                if any(not math.isfinite(pt.x) or not math.isfinite(pt.y) for pt in ring.points):
                    raise ValueError("Координаты должны быть конечными числами")
        return geometry
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("Некорректная геометрия") from exc


def payload(record: PolygonRecord) -> dict:
    return {**record.to_dict(), "wkt": to_wkt(record.geometry)}


def missing(polygon_id: str):
    return HTTPException(404, f"Полигон '{polygon_id}' не найден")


def owned(polygon_id: str, user: str) -> PolygonRecord:
    record = get_repository().get(polygon_id, owner_id=user)
    if record is None:
        raise missing(polygon_id)
    return record


@app.options("/{path:path}", include_in_schema=False)
def options():
    return Response(status_code=204, headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-User-Id",
    })


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def map_page():
    return template.read_text(encoding="utf-8").replace("{polygon_count}", "—")


@app.get(
    "/health", response_model=schemas.Health,
    summary="Состояние сервиса", tags=["Сервис"],
)
def health():
    with lock:
        return {"status": "ok", "polygon_count": get_repository().count()}


@app.get(
    "/stats", response_model=schemas.Stats,
    summary="Количество полигонов пользователя и статистика индекса", tags=["Сервис"],
)
def stats(user: Owner):
    with lock:
        repo = get_repository()
        count = repo.count_by_owner(user)
        return {"polygon_count": count, "index": {**repo.index_stats(), "polygon_count": count}}


@app.get(
    "/polygons", response_model=schemas.PolygonList,
    summary="Список своих полигонов", tags=["Полигоны"],
)
def list_polygons(user: Owner):
    with lock:
        records = get_repository().list_by_owner(user)
        return {"count": len(records), "polygons": [payload(r) for r in records]}


@app.post(
    "/polygons", status_code=201, response_model=schemas.PolygonResponse,
    summary="Создать полигон из GeoJSON или WKT", tags=["Полигоны"],
)
def create_polygon(body: schemas.PolygonCreate, user: NewOwner):
    geometry = parse_geometry(body)
    with lock:
        record = get_repository().create(body.name, geometry, user, body.properties)
        return payload(record)


@app.get(
    "/polygons/{polygon_id}", response_model=schemas.PolygonResponse,
    summary="Получить полигон по ID", tags=["Полигоны"],
    responses=missing_response,
)
def get_polygon(polygon_id: str, user: Owner):
    with lock:
        return payload(owned(polygon_id, user))


@app.put(
    "/polygons/{polygon_id}", response_model=schemas.PolygonResponse,
    summary="Изменить указанные поля полигона", tags=["Полигоны"],
    responses=missing_response,
)
def update_polygon(polygon_id: str, body: schemas.PolygonUpdate, user: Owner):
    geometry = parse_geometry(body) if body.wkt or body.geometry else None
    with lock:
        record = get_repository().update(
            polygon_id, name=body.name, geometry=geometry, properties=body.properties, owner_id=user,
        )
        if record is None:
            raise missing(polygon_id)
        return payload(record)


@app.delete(
    "/polygons/{polygon_id}",
    summary="Удалить полигон", tags=["Полигоны"],
    responses=missing_response,
)
def delete_polygon(polygon_id: str, user: Owner) -> dict[str, str]:
    with lock:
        if not get_repository().delete(polygon_id, owner_id=user):
            raise missing(polygon_id)
    return {"message": f"Полигон '{polygon_id}' удалён"}


@app.post(
    "/query/point-in-polygon", response_model=schemas.Matches,
    summary="Найти все зоны, содержащие точку", tags=["Поиск"],
)
def find_polygons(body: schemas.PointQuery, user: Owner):
    with lock:
        records = get_repository().find_containing_point(
            Point.from_list(body.point), user, body.algorithm, body.include_boundary,
        )
        return {
            **body.model_dump(),
            "matching_count": len(records),
            "matching_polygons": [payload(r) for r in records],
        }


@app.post(
    "/import", response_model=schemas.ImportReport,
    summary="Загрузить FeatureCollection или отправить запрос Overpass QL", tags=["Импорт"],
    responses={
        413: {"model": schemas.Error, "description": "Тело запроса больше 32 МиБ"},
        502: {"model": schemas.Error, "description": "Ошибка Overpass"},
    },
)
def import_polygons(
    request: Request,
    body: schemas.FeatureCollection | schemas.OverpassQuery,
    user: NewOwner,
    format: Literal["geojson", "overpass"] = "geojson",
):
    if len(request.query_params.getlist("format")) > 1:
        raise ValueError("Укажите один формат импорта")
    if format == "overpass":
        if not isinstance(body, schemas.OverpassQuery):
            raise ValueError("Поле query обязательно")
        try:
            collection = overpass.to_feature_collection(overpass.fetch(body.query))
        except overpass.OverpassError as exc:
            raise HTTPException(502, str(exc)) from exc
    else:
        if not isinstance(body, schemas.FeatureCollection):
            raise ValueError("Ожидается GeoJSON FeatureCollection")
        collection = body.model_dump()
    with lock:
        return import_geojson(collection, get_repository(), user)


def calculate(operation: str, body: schemas.Operation, user: str):
    with lock:
        geometries = [owned(pid, user).geometry for pid in body.polygon_ids]
    if operation == "union":
        result = ops.union(geometries)
    elif operation == "intersection":
        result = ops.intersection(geometries)
    elif operation == "difference":
        result = ops.difference(geometries[0], geometries[1:])
    else:
        if len(geometries) != 1:
            raise ValueError("Для buffer нужен ровно один полигон")
        result = ops.buffer(geometries[0], body.distance)
    return {
        "operation": operation,
        "polygon_ids": body.polygon_ids,
        "geometry": result.to_geojson() if result else None,
        "wkt": to_wkt(result) if result else None,
    }


@app.post(
    "/operations/union", response_model=schemas.OperationResult,
    summary="Объединить два или более полигонов", tags=["Операции"],
    responses=missing_response,
)
def union(body: schemas.Operation, user: Owner):
    return calculate("union", body, user)


@app.post(
    "/operations/intersection", response_model=schemas.OperationResult,
    summary="Найти общую область полигонов", tags=["Операции"],
    responses=missing_response,
)
def intersection(body: schemas.Operation, user: Owner):
    return calculate("intersection", body, user)


@app.post(
    "/operations/difference", response_model=schemas.OperationResult,
    summary="Вычесть остальные полигоны из первого", tags=["Операции"],
    responses=missing_response,
)
def difference(body: schemas.Operation, user: Owner):
    return calculate("difference", body, user)


@app.post(
    "/operations/buffer", response_model=schemas.OperationResult,
    summary="Расширить или сузить один полигон", tags=["Операции"],
    responses=missing_response,
)
def buffer(body: schemas.Buffer, user: Owner):
    return calculate("buffer", body, user)
