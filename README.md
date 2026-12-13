# Polygon Service

Сервис для хранения полигонов и проверки, попадает ли точка в геометрию.
REST API и веб-карта на OpenStreetMap: полигоны рисуются на карте, точка проверяется кликом.

- Polygon с отверстиями и MultiPolygon, форматы GeoJSON и WKT
- Два алгоритма point-in-polygon: ray casting и winding number
- Три состояния точки: внутри, снаружи, на границе
- Два пространственных индекса: равномерная сетка и R-Tree
- Объединение, пересечение, разность и буфер полигонов
- У каждого пользователя свой набор полигонов
- Хранилище в памяти или в PostgreSQL/PostGIS

## Запуск

Нужен Python 3.10+.

```bash
python -m pip install -e .
python -m uvicorn api.app:app --host 127.0.0.1 --port 8080
```

Откройте [карту](http://127.0.0.1:8080/), [Swagger UI](http://127.0.0.1:8080/docs) или [ReDoc](http://127.0.0.1:8080/redoc). Схема API доступна в [OpenAPI JSON](http://127.0.0.1:8080/openapi.json).

Для проверки в Swagger создайте полигон через `POST /polygons`, затем вызовите `POST /query/point-in-polygon` с точкой из примера. В обоих запросах укажите один и тот же `X-User-Id` или используйте cookie браузера.

Запуск через `python main.py` также поддерживается. Флаги и переменная `PORT` в таблице относятся к `main.py`. При прямом запуске Uvicorn задайте порт через `--port`, а хранилище и индекс через переменные окружения. На macOS и Linux вместо `python` обычно `python3`, на Windows — `py -3`, если `python` не находится.

| Флаг | Переменная | По умолчанию | |
|---|---|---|---|
| `--port` | `PORT` | `8080` | порт |
| `--index` | `INDEX_TYPE` | `grid` | индекс: `grid` или `rtree` |
| `--cell-size` | `CELL_SIZE` | `1.0` | размер ячейки сетки, в единицах координат |
| `--storage` | `STORAGE` | `memory` | хранилище: `memory` или `postgres` |
| — | `DATABASE_URL` | — | строка подключения для `postgres` |

Сервис слушает только `127.0.0.1`. Для координат lng/lat шаг `1.0` — это градус, для города лучше `0.02`–`0.05`:

```bash
python main.py --index grid --cell-size 0.02
```

Запуск PostGIS через Docker Compose, миграция и настройка подключения описаны в [документации хранилища](docs/storage.md).

## Тесты

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
```

Основной набор проверяет геометрию, индексы, хранилище и HTTP API. Команды для прогона с PostGIS приведены в [документации хранилища](docs/storage.md#тесты).

## API

Полигоны привязаны к пользователю. Его идентификатор передаётся заголовком `X-User-Id` или cookie `ps_uid`. Веб-интерфейс получает cookie сам при первом создании полигона. Без идентификатора чтение и проверка точки вернут `400`.

| Метод | Путь | |
|---|---|---|
| `GET` | `/` | веб-интерфейс |
| `GET` | `/health` | статус сервиса |
| `GET` | `/stats` | статистика индекса |
| `GET` | `/polygons` | полигоны пользователя |
| `POST` | `/polygons` | создать |
| `GET` `PUT` `DELETE` | `/polygons/{id}` | получить, изменить, удалить |
| `POST` | `/query/point-in-polygon` | найти полигоны, содержащие точку |
| `POST` | `/import` | [GeoJSON или Overpass](docs/ingest.md) |
| `POST` | `/operations/{union,intersection,difference,buffer}` | операция над полигонами |

Ошибки приходят как `{"error": "..."}` с кодом `400`, `404` или `500`.

### Создать полигон

Геометрию можно передать в GeoJSON или WKT:

```http
POST /polygons
X-User-Id: demo
Content-Type: application/json

{
  "name": "Зона А",
  "wkt": "POLYGON ((37.6 55.7, 37.7 55.7, 37.7 55.8, 37.6 55.8, 37.6 55.7))",
  "properties": {"region": "Moscow"}
}
```

```json
{
  "name": "Зона А",
  "geometry": {
    "type": "Polygon",
    "coordinates": [[[37.6, 55.7], [37.7, 55.7], [37.7, 55.8], [37.6, 55.8], [37.6, 55.7]]]
  }
}
```

Первое кольцо — внешний контур, следующие — отверстия. В ответе полигон приходит сразу в обоих форматах.

### Проверить точку

```http
POST /query/point-in-polygon
X-User-Id: demo
Content-Type: application/json

{"point": [37.65, 55.75], "algorithm": "ray_casting", "include_boundary": true}
```

| Поле | |
|---|---|
| `point` | `[x, y]` или `[lng, lat]`, обязательно |
| `algorithm` | `ray_casting` (по умолчанию) или `winding_number` |
| `include_boundary` | считать ли точку на границе попаданием, по умолчанию `true` |

В ответе — все полигоны, которые содержат точку.

### Операции над полигонами

```http
POST /operations/intersection
X-User-Id: demo
Content-Type: application/json

{"polygon_ids": ["<id-1>", "<id-2>"]}
```

| Операция | `polygon_ids` | |
|---|---|---|
| `union` | 2 и больше | объединение |
| `intersection` | 2 и больше | пересечение |
| `difference` | 2 и больше | из первого вычитаются остальные |
| `buffer` | ровно 1, плюс поле `distance` | расширение (`distance > 0`) или сжатие (`< 0`) в единицах координат |

Ответ — `geometry` в GeoJSON и `wkt`. Если результат пустой (например, полигоны не пересекаются), оба поля равны `null`, код `200`. Невалидная входная геометрия, например самопересекающийся контур, перед операцией исправляется.

## Как это работает

**Ray casting** — из точки проводится луч вправо и считаются пересечения с рёбрами: нечётное число — внутри.
**Winding number** — считается, сколько раз контур обходит точку: не ноль — внутри. Устойчивее к самопересечениям.
Оба работают за O(n) на кольцо. Перед ними точка проверяется на попадание на ребро с допуском `1e-10`.

| Случай | Результат |
|---|---|
| точка на ребре или в вершине | `on_boundary` |
| точка внутри отверстия | `outside` |
| точка на границе отверстия | `on_boundary` |
| точка в нескольких полигонах | возвращаются все |

Чтобы не проверять точку против всех полигонов, индекс сначала отбирает кандидатов по ограничивающим прямоугольникам:

- **`grid`** — равномерная сетка, поиск ячейки за O(1). Быстрее на запросах, но зависит от `--cell-size`: при неудачном шаге резко растут время построения и память.
- **`rtree`** — R-Tree на `libspatialindex`, O(log n). Не требует настройки и экономнее по памяти, когда полигоны сильно различаются по размеру.

Замеры на синтетике и районах Москвы — в [docs/benchmarks.md](docs/benchmarks.md).

## Бенчмарки

```bash
pip install psutil
python benchmarks/bench_index.py -n 10000 -q 10000
python benchmarks/fetch_moscow.py
python benchmarks/bench_moscow.py --cell-size 0.05
```

`--out путь.csv` сохраняет сырые результаты. Прогоны, на которых построен отчёт, лежат в `benchmarks/results/`.

## Структура

```
geometry/
  types.py           Point, Ring, Polygon, MultiPolygon
  algorithms.py      ray casting, winding number
  ops.py             операции над полигонами через shapely
  wkt.py             парсер и сериализатор WKT
  spatial_index.py   интерфейс индекса
  index.py           GridIndex
  rtree_index.py     RTreeIndex
storage/
  repository.py      хранилище полигонов
api/
  app.py             маршруты FastAPI и OpenAPI
  schemas.py         модели запросов и ответов Pydantic
  server.py          выбор хранилища и запуск Uvicorn
  templates/         веб-интерфейс на Leaflet
benchmarks/          сравнение индексов
docs/                аналитика, план, бэклог, отчёт по бенчмаркам
tests/test_all.py
main.py
```

## Ограничения

- В режиме memory данные пропадают после перезапуска. Для постоянного хранения используйте PostgreSQL/PostGIS.
- Только Polygon и MultiPolygon; WKB не поддерживается.
- Запросы к данным обрабатываются по одному — сервис рассчитан на демо и небольшую нагрузку.
- Пользователь определяется по `X-User-Id` или cookie без паролей — это разделение данных, а не защита.
