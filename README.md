# mosdata-health

[![CI](https://github.com/userxp2000/mosdata-health/actions/workflows/ci.yml/badge.svg)](https://github.com/userxp2000/mosdata-health/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Health checker и linter для открытых данных Москвы (data.mos.ru).

## Почему это существует

Официальный API data.mos.ru мощный, но его документация не покрывает все нюансы работы с ответами:

- Публичный путь к метаданным неочевиден. Портал — Angular SPA, и он отвечает **HTTP 200 с HTML** на любой несуществующий путь. Реальный базовый путь — `/api/v2/odata`, и чтобы его найти, пришлось разбирать фронтенд-бандлы.
- Прямой ссылки на данные в метаданных нет. Файл выпуска отдаётся как ZIP на **другом хосте** (`data-v2.mos.ru`), а его адрес нужно доставать из DCAT-подобного манифеста `export/meta`.
- Даты приходят в формате `DD.MM.YYYY HH:MM:SS`, а не в ISO 8601 — `datetime.fromisoformat` на них падает.
- Нет короткого кода ведомства, только длинное название (`generalInfo.oiv.name`).
- Объявленная схема может расходиться с данными: у датасета 62743 колонка `ID` есть в структуре, но отсутствует во всех 6756 строках.

Проект не просто потребляет API — он валидирует ответы, документирует edge cases и формирует отчёты о качестве данных. Подробности — в [docs/api-notes.md](docs/api-notes.md).

## Быстрый старт

```bash
git clone https://github.com/userxp2000/mosdata-health.git
cd mosdata-health
pip install -e .
```

Проверка датасета:

```bash
mosdata-health check 62743                      # отчёт по умолчанию в report.md
mosdata-health check 62743 --output my_report.md
```

Batch-режим по каталогу (v0.2.0):

```bash
mosdata-health batch --limit 20 --offset 0 --concurrency 4 --output-dir reports
```

По умолчанию `batch` берёт N самых скачиваемых датасетов (v0.4.3) — счётчик
`stat.numberDownloads` из метаданных портала:

```bash
mosdata-health batch --limit 20                       # топ-20 по скачиваниям
mosdata-health batch --limit 20 --order catalog       # в порядке каталога (как раньше)
```

История проверок в SQLite (v0.3.0):

```bash
mosdata-health check 62743 --db history.db      # сохранить и показать diff «было / стало»
mosdata-health batch --db history.db            # сохранять результаты батча
mosdata-health history 62743 --db history.db    # таблица истории проверок
```

Leaderboard по ведомствам и HTML-отчёты (v0.4.0):

```bash
mosdata-health check 62743 --format html --output report.html
mosdata-health leaderboard --db history.db --output leaderboard.md
```

Усиленное логирование (v0.4.2) — глобальный флаг `--verbose` / `-v`:

```bash
mosdata-health --verbose batch --limit 20    # DEBUG-уровень, HTTP-запросы, неизвестные ведомства
```

Streaming больших датасетов (v0.4.4) включается автоматически: релизы тяжелее
`STREAM_THRESHOLD_BYTES` (100 МБ) скачиваются во временный файл, а правила
разбирают их потоково — память не растёт с размером датасета.

Пайплайн: `Discovery → Fetcher → Linter → Reporter`. Вердикт «healthy» означает отсутствие ошибок; предупреждения его не блокируют.

## Правила валидации

### Ошибки (❌)

| Код | Описание |
|---|---|
| `E001_CONTENT_TYPE_MISMATCH` | Ожидался `application/json`, получен другой тип (часто HTML-страница ошибки) |
| `E002_INVALID_JSON` | Тело не парсится как JSON: обрыв, кодировка, BOM |

### Предупреждения (⚠️)

| Код | Описание |
|---|---|
| `W001_EMPTY_PAYLOAD` | JSON валиден, но пуст (`null`, `[]`, `{}`) |
| `W002_CELLS_NOT_DICT` | Поле `Cells` существует, но не является объектом |
| `W003_SCHEMA_COLUMN_MISSING` | Колонка объявлена в структуре, но отсутствует в данных |

### Информация (ℹ️)

| Код | Описание |
|---|---|
| `I001_FLAT_ROWS_PATTERN` | Плоский массив строк — актуальный формат data.mos.ru |
| `I001_MOS_RU_CELLS_PATTERN` | Паттерн `Cells`: массив объектов с вложенным словарём |
| `I002_GLOBAL_ID_PRESENT` | Присутствует поле `global_id` (конвенция mos.ru) |

## Недокументированные нюансы API Москвы

### 1. SPA отвечает 200 на любой путь

Проверка статус-кода ничего не гарантирует. Единственный надёжный признак успеха —
`Content-Type: application/json`. Путь `/api/v1/opendata/{id}` из старой документации
не существует.

### 2. Цепочка до файла данных

```
GET /api/v2/odata/datasets/62743                     → метаданные, release, схема
GET /api/v2/odata/export/meta?id=62743&format=json   → манифест со ссылками
GET https://data-v2.mos.ru/api/v2/odata/export/catalog?idFile=40010611  → ZIP с JSON
```

Обратите внимание на второй хост: `data-v2.mos.ru`, а не `data.mos.ru`.

### 3. Даты не в ISO 8601

```python
from mosdata_health.discovery import parse_mos_date

parse_mos_date("23.10.2026 00:00:38")  # datetime(2026, 10, 23, 0, 0, 38)
```

### 4. Короткое название ведомства

API возвращает только длинное имя. Неизвестное имя даёт `UNKNOWN`, а не первое слово —
иначе разные ведомства слились бы в одну строку рейтинга:

```python
from mosdata_health.owners import normalize_owner

normalize_owner("Департамент транспорта и развития дорожно-транспортной инфраструктуры города Москвы")
# 'ДТИ'
```

### 5. Реальная структура данных

```json
[
  {"NameOfStation": "Митино", "Line": "Арбатско-Покровская линия",
   "Year": 2021, "Quarter": "I квартал",
   "IncomingPassengers": 1913498, "OutgoingPassengers": 1829031,
   "global_id": 1138975996}
]
```

Данные плоские. Паттерн с вложенным `Cells` встречается в старых выгрузках, и инструмент
распознает оба варианта.

## Дорожная карта

- ✅ **v0.2.0** — batch-режим по каталогу: `asyncio.Semaphore`, rate limiting, retry с exponential backoff
- ✅ **v0.3.0** — SQLite-история проверок, сравнение «было / стало»
- ✅ **v0.4.0** — отчёты по ведомствам (leaderboard) и HTML-рендеринг через Jinja2
- ✅ **v0.4.4** — streaming для датасетов больше 100 МБ: скачивание во временный файл, потоковый разбор JSON
- **v1.0.0** — публикация на PyPI и релизный пост на Мос.Хабе

## Разработка

```bash
pip install -e ".[dev]"

pytest --cov              # 216 тестов, 100% branch coverage, сеть не требуется
mypy src/                 # strict
ruff check src tests scripts
ruff format --check src tests scripts
```

Тесты не ходят в сеть: HTTP подменяется `httpx.MockTransport`, поэтому набор работает
офлайн и в CI (`.github/workflows/ci.yml`). CI запускается на каждый push и pull request
и проверяет только код и фикстуры — сетевые проверки в него не входят, поэтому он не
бывает красным из-за недоступности портала.

Снимки реальных ответов API лежат в `tests/fixtures/` (датасет 62743, персональные данные
ответственного лица и издателя вычищены). Они фиксируют фактическое поведение портала:
8 объявленных колонок, отсутствие `ID` в строках, даты в формате `DD.MM.YYYY`.

## Живая история качества

Live-проверка отделена от CI: GitHub-hosted раннеры не достают до портала
(`data.mos.ru` то не резолвится, то отдаёт TCP-таймаут — похоже на гео-фильтр),
поэтому отчёт генерируется локально на машине с доступом к порталу:

```bash
python scripts/publish_report.py                 # датасет 62743, ветка reports
python scripts/publish_report.py --dataset 1234  # другой датасет
```

Скрипт прогоняет `mosdata-health check`, собирает ветку
[`reports`](https://github.com/userxp2000/mosdata-health/tree/reports) (только отчёты,
без кода) во временном каталоге и пушит `reports/62743.md`. Ветка `main` не засоряется
бот-коммитами, а каждый запуск добавляет коммит с новым отчётом — так складывается
история проверок.

Для ручного запуска в облаке оставлен `workflow_dispatch`
(`.github/workflows/publish-report.yml`) — он пригодится, если появится раннер с
доступом к порталу.

## Лицензия

MIT. См. [LICENSE](LICENSE).

## Автор

Антон Подосинников — экономист, Data Science инженер, Санкт-Петербург.

- GitHub: [@userxp2000](https://github.com/userxp2000)
- Репозиторий: [userxp2000/mosdata-health](https://github.com/userxp2000/mosdata-health)