# Хранилище полигонов

Polygon Service поддерживает режимы `memory` и `postgres`. В режиме `memory` Python хранит полигоны до завершения процесса. В режиме `postgres` их записывает PostgreSQL с расширением PostGIS, поэтому данные переживают перезапуск сервиса.

## Запуск PostGIS для разработки

Из корня репозитория запустите базу и установите зависимости:

```bash
docker compose -f docker-compose.dev.yml up -d --wait
python -m pip install rtree shapely psycopg2-binary
```

Compose поднимает PostgreSQL 16 с PostGIS 3.4 и публикует порт `5433` на `127.0.0.1`. При первом запуске SQL-миграция применяется автоматически. Данные записываются в том `postgis_data`. Порт можно изменить через `POSTGIS_PORT`, пароль разработчика — через `POSTGRES_PASSWORD`. При изменении настроек обновите и строку подключения.

PowerShell:

```powershell
$env:STORAGE = "postgres"
$env:DATABASE_URL = "postgresql://polygon_service:polygon_service@127.0.0.1:5433/polygon_service"
python main.py
```

Bash:

```bash
export STORAGE=postgres
export DATABASE_URL=postgresql://polygon_service:polygon_service@127.0.0.1:5433/polygon_service
python main.py
```

Откройте `http://127.0.0.1:8080`. Указанный пароль предназначен для локальной базы разработки. Для отдельной базы передайте её строку подключения через переменную окружения.

Флаг `--storage` имеет приоритет над `STORAGE`. Например, `python main.py --storage memory --index rtree` запускает режим в памяти. Без флага и `STORAGE` используется `memory`. Настройки `INDEX_TYPE`, `--index`, `CELL_SIZE` и `--cell-size` управляют индексом в режиме `memory`. Для `postgres` база использует GiST.

## Миграция схемы

Для уже созданного тома Compose или после обновления файлов примените миграцию вручную:

```bash
docker compose -f docker-compose.dev.yml exec -T postgis psql -v ON_ERROR_STOP=1 -U polygon_service -d polygon_service -f /docker-entrypoint-initdb.d/20_create_polygons.sql
```

Для отдельной базы с установленным PostGIS примените тот же SQL с ролью, у которой есть права создать расширение и таблицу:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/001_create_polygons.sql
```

Файл создаёт расширение `postgis`, таблицу `polygons`, GiST по `geometry` и B-tree по `owner_id`. В таблице хранятся идентификатор, имя, владелец, двухмерная геометрия EPSG:4326, свойства JSONB и время создания и изменения. При повторном запуске миграция сохраняет существующие записи.

Полигоны из работающего режима `memory` можно забрать до его остановки через `GET /polygons` для каждого владельца. После переключения создайте их через `POST /polygons`, передав `name`, `geometry`, `properties` и прежний `X-User-Id`. API выдаст новые ID. Если приложение хранит ссылки на старые ID, сохраните соответствие из ответов API.

## Поиск и границы

Оба режима возвращают только полигоны запрошенного владельца. Списки и результаты поиска отсортированы по времени создания, при равном времени — по ID. Геометрия передаётся между сервисом и БД в бинарном формате WKB, поэтому `Polygon`, `MultiPolygon` и отверстия сохраняются при чтении.

В режиме `postgres` индекс отбирает прямоугольники-кандидаты, `ST_Contains` проверяет внутреннюю область, а `ST_Covers` учитывает также границу, в том числе границу отверстия. Для геометрии, которую PostGIS отмечает невалидной, сервис использует прежний алгоритм Python. Параметр `algorithm` остаётся в API и влияет на поиск в режиме `memory` и на эту проверку невалидных геометрий. Для валидных объектов PostGIS проверяет границу средствами GEOS. Для почти совпадающих координат результат может отличаться от алгоритмов Python с числовым допуском.

## Тесты

```bash
python -m pip install pytest
python -m pytest -q
```

По умолчанию основной набор использует `memory`. Интеграционным тестам требуется `TEST_DATABASE_URL` с адресом отдельной тестовой базы. Тесты создают и удаляют собственные схемы. Сначала подготовьте тестовую БД с расширением PostGIS или дайте тестовой роли права на его создание. Для прогона всего набора с репозиторием и API на PostGIS задайте `TEST_STORAGE=postgres`.

PowerShell:

```powershell
docker compose -f docker-compose.dev.yml exec -T postgis createdb -U polygon_service polygon_service_test
$env:TEST_DATABASE_URL = "postgresql://polygon_service:polygon_service@127.0.0.1:5433/polygon_service_test"
$env:TEST_STORAGE = "postgres"
python -m pytest -q
```

С `TEST_STORAGE=memory` и тем же тестовым URL основной набор проверяет режим в памяти, а отдельные интеграционные тесты продолжают проверять PostGIS. Если адрес тестовой БД отсутствует или она недоступна, интеграционные тесты в режиме `memory` пропускаются.
