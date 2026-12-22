# SoundsMap — граф коллабораций российских рэп-артистов

Проект собирает данные из Spotify Web API, строит взвешенный граф коллабораций артистов и визуализирует его в браузере (force-directed граф на D3.js).

> Это **прототип**: объём сбора ограничен, коллаборации выводятся косвенно через `artists[]` треков, часть метаданных может отсутствовать. Архитектура допускает смену источника данных (MusicBrainz, Deezer, Discogs) и развитие.

## Структура проекта

```
SoundsMap/
├── backend/
│   ├── main.py              # FastAPI: /api/graph, /api/health, статика frontend
│   └── requirements.txt
├── data/
│   ├── raw/                 # сырые ответы Spotify (очищается каждый запуск)
│   ├── cache/               # кэш успешных ответов (переживает перезапуски)
│   ├── graph/
│   │   ├── nodes.json       # узлы графа (артисты)
│   │   ├── edges.json       # рёбра (коллаборации)
│   │   └── graph_report.txt
│   ├── collection_log.jsonl
│   └── report.txt
├── frontend/
│   ├── index.html
│   ├── css/style.css
│   └── js/{api.js, graph.js, main.js}
├── collect_artists.py       # сбор данных из Spotify
├── create_graph.py          # построение графа из data/raw
├── .env                     # креды Spotify (не коммитить)
└── artists.txt              # список сидов (имена или Spotify ID)
```

## Требования

- Python 3.10+ (код также работает на 3.8, но рекомендуется 3.10+)
- Spotify-приложение с Client Credentials (или access token)
- Браузер с поддержкой ES2020

## 1. Установка

```bash
git clone <repo-url> SoundsMap
cd SoundsMap

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r backend/requirements.txt
pip install certifi              # нужен collect_artists.py для SSL
```

Проверь, что зависимости видны **именно в venv**:

```bash
which python                     # должен быть .../SoundsMap/.venv/bin/python
python -c "import fastapi, uvicorn; print(fastapi.__version__, uvicorn.__version__)"
```

> ⚠️ **Важно:** если `which uvicorn` указывает на системный путь (`/Library/Frameworks/.../bin/uvicorn` или `/usr/local/bin/uvicorn`), а не на `.venv/bin/uvicorn`, запускай сервер через `python -m uvicorn ...` (см. раздел 6). Иначе uvicorn поднимется системным Python без `fastapi` и упадёт с `ModuleNotFoundError: No module named 'fastapi'`.

## 2. Настройка `.env`

Создай `.env` в корне проекта (рядом с `collect_artists.py`):

**Вариант A — Client Credentials (рекомендуется):**

```dotenv
SPOTIFY_CLIENT_ID=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
SPOTIFY_CLIENT_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

**Вариант B — статический токен (живёт ~1 час, для коротких прогонов):**

```dotenv
SPOTIFY_ACCESS_TOKEN=BQ...
```

Приоритет: если задан `SPOTIFY_ACCESS_TOKEN` / `SPOTIFY_API_KEY`, пара `CLIENT_ID/SECRET` игнорируется.

## 3. Подготовка сидов

Создай `artists.txt` — по одному артисту на строку. Можно смешивать имена и 22-символьные Spotify ID:

```
PHARAOH
GONE.Fludd
SEEMEE
FEDUK
Boulevard Depo
```

Для имён скрипт делает `/v1/search?type=artist` и требует **точного** совпадения (case-insensitive). Если не находит — пишет `no exact name match` в `data/report.txt`; тогда подставь Spotify ID.

## 4. Сбор данных

```bash
python collect_artists.py artists.txt
```

- Собирает до `TARGET = 50` артистов (константа в шапке скрипта).
- Троттлинг `MIN_INTERVAL = 1` сек между запросами — прогон занимает десятки минут. Это нормально.
- `data/raw` очищается в начале запуска, но успешные ответы предварительно копируются в `data/cache/`, поэтому повторный запуск идёт из кэша.
- Лог: `data/collection_log.jsonl`, отчёт: `data/report.txt`.
- Коллаборации извлекаются из `artists[]` на треках альбомов; `related-artists` и shared-tracks не используются.

## 5. Построение графа

```bash
python create_graph.py
```

Читает `data/raw/*.json`, пишет:

- `data/graph/nodes.json` — артисты (`id`, `name`, `genres`, `total_collabs`, ...)
- `data/graph/edges.json` — коллаборации (`source`, `target`, `collab_count`, `weight`, `track_ids`)
- `data/graph/graph_report.txt` — сводка (top-10 рёбер, изолированные узлы и т.п.)

Вес ребра: `w(A,B) = collab_count / sqrt(total_collabs(A) * total_collabs(B))`.

Треки дедуплицируются по `track_id`; узлы — объединение метаданных и участников коллабораций (изолированные не теряются).

## 6. Запуск backend + frontend

**Рекомендуемый способ (гарантированно использует venv):**

```bash
python -m uvicorn backend.main:app --reload --port 8000
```

Альтернативы, если уверен в путях:

```bash
.venv/bin/uvicorn backend.main:app --reload --port 8000
# или после активации venv:
uvicorn backend.main:app --reload --port 8000
```

Открой **http://localhost:8000/**.

Backend отдаёт:

| Метод | Путь | Ответ |
|---|---|---|
| GET | `/api/graph` | `{"nodes": [...], "edges": [...]}` |
| GET | `/api/health` | `{"status": "ok", "nodes": N, "edges": M}` |
| GET | `/` | `frontend/index.html` |

Если `frontend/` отсутствует — на `/` вернётся JSON-заглушка. Если `data/graph/*.json` ещё не собраны — `/api/graph` вернёт 503.

## 7. Проверка

```bash
curl http://localhost:8000/api/health
# {"status":"ok","nodes":...,"edges":...}
```

В браузере:

- узлы — артисты (размер/цвет по `total_collabs`);
- клик по узлу → панель со связями и метаданными;
- клик по ребру → список `track_ids`;
- поиск — по имени или ID;
- фильтр «Мин. коллабораций» скрывает тонкие рёбра и «сирот»;
- зум колёсиком, пан перетаскиванием, drag узлов.

## 8. Полный цикл с нуля

```bash
python collect_artists.py artists.txt
python create_graph.py
python -m uvicorn backend.main:app --reload --port 8000
```

## Частые проблемы

| Симптом | Решение |
|---|---|
| `ModuleNotFoundError: No module named 'fastapi'` при запуске `uvicorn` | `which uvicorn` указывает на системный Python. Запусти `python -m uvicorn backend.main:app --reload --port 8000` или `.venv/bin/uvicorn ...`; проверь `which python` и `python -c "import fastapi"` |
| `FileNotFoundError: /Users/a1/Desktop/artists.txt` | передай путь к сидам аргументом: `python collect_artists.py artists.txt` |
| `Missing credentials...` | проверь `.env` в корне проекта |
| `STOP early: Spotify returned 401` | статический токен протух → используй `CLIENT_ID/SECRET` |
| `no exact name match` | имя не совпало с выдачей Spotify → подставь ID |
| `/api/graph` → 503 | не запущен `create_graph.py` или нет `data/graph/*.json` |
| В графе есть `name: null` | артист-соавтор не запрашивался отдельно через `/artists/{id}` — это ожидаемо; фронтенд подставляет `id` как подпись |

## Ограничения прототипа

- Объём сбора ограничен 50 артистами; граф не претендует на полноту сцены.
- Коллаборации выводятся косвенно из `artists[]` на треках альбомов (без shared-tracks и related-artists).
- Часть соавторов может не иметь метаданных (`name: null`, пустые `genres`).
- SVG-рендер рассчитан на десятки узлов и сотни рёбер; при росте данных потребуется Canvas/WebGL.
- CORS открыт на `*` — только для dev.
- Нет автотестов; проверка выполнялась вручную.

## Направления развития

- Расширение источников: MusicBrainz, Deezer, Discogs.
- Дозапрос метаданных для всех соавторов.
- Кластеризация (Louvain / connected components), центральность, кратчайшие пути.
- Переход на Canvas/WebGL при росте объёма.
- Автотесты (pytest, Playwright), CI.
- Экспорт подграфа (GraphML/CSV/JSON).

## Заметки

- `collect_artists.py` **не** использует related-artists и shared-tracks.
- `create_graph.py` не требует сети — работает только с `data/raw`.
- Кэш — `data/cache/{endpoint}_{sha1(url)}.json`.
- Креды — только через `.env`, не коммитятся.
- Если `uvicorn` резолвится в системный Python — всегда используй `python -m uvicorn ...` из активированного venv.