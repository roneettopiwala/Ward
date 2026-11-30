# Ward

Ward is a city planning simulator for Toronto. Pick a building or lot on a
3D map (or draw a new area), describe what you want to build in plain
English, and Ward shows you:

1. **Pros and cons** computed from real city data: zoning, transit, parks,
   schools, heritage and nearby places.
2. **Reactions from AI personas** based on the people who actually live and
   work in that neighbourhood, drawn from census data and real residents'
   comments on past planning applications.

It covers the whole City of Toronto (old Toronto, North York, Scarborough,
Etobicoke, York and East York).

## How it works

```
"a 30-storey condo with a daycare"
        │
        ▼
  Parser (Haiku) ──► structured proposal (type, params, geometry)
        │
        ▼
  Fact sheet (PostGIS) ──► computed metrics, no LLM numbers
        │
        ├──► Pros and cons (Opus) turn the facts into text
        │
        └──► Persona agents (Sonnet), in parallel
               • sampled from census data for the area
               • personal impact (distance, routes, lost places) computed in code
               • grounded in real comments via pgvector retrieval
        │
        ▼
  Streamed to the side panel (server-sent events)
```

- **Edits are an overlay.** Base city data is never changed. A session is a
  set of removed features plus a list of proposals.
- **The LLM never invents numbers.** Metrics are computed with PostGIS; the
  model only writes them up. Every LLM response is validated with Pydantic
  and retried once on failure.
- **Personas come from data, not reputation.** Homes are random points
  within their census area, so nothing maps to a real person. Prompts never
  label a neighbourhood.
- **Building types live in a catalog** (`api/catalog/*.yaml`), one file per
  use class (residential, retail, transit...). New types are added there,
  not in code.

## Evaluation

`api/scripts/eval_*` replays past Toronto development applications with
the real comments held out, then compares the personas with what residents
actually said:

- Personas raised **84%** of residents' top themes.
- **0%** of persona quotes stigmatized the area.
- The stance mix (support vs oppose) is still often off from real residents.

## Stack

| Part     | Tools                                                      |
| -------- | ---------------------------------------------------------- |
| Frontend | Next.js, React, TypeScript, Tailwind, Zustand              |
| Map      | MapLibre GL (2.5D extrusions), PMTiles, Terra Draw, Turf   |
| Backend  | FastAPI, Pydantic, async SQLAlchemy                        |
| Data     | PostgreSQL, PostGIS, pgvector, pg_trgm, Redis              |
| LLMs     | Claude (Haiku, Sonnet, Opus) via LiteLLM                   |
| Pipeline | Python ingest scripts, Tippecanoe for tiles                |

## Repo layout

```
web/        Next.js app: main menu, saved sessions, map, prompt bar, side panel
api/        FastAPI app
  routes/     /health, /features, /proposals, /search, /stats
  services/   spatial queries, fact sheet, pros/cons, persona engine
  catalog/    building type catalog (YAML)
  scripts/    checks and evaluation
pipeline/   offline data ingest, tile building, comment embedding
docs/       database schema, phase briefs, design file
```

## Running it locally

You need Docker, Python 3.11+, Node 20+, and an Anthropic API key.
Building map tiles also needs `tippecanoe`, and reading staff reports needs
`pdftotext` (`sudo apt install tippecanoe poppler-utils`).

```bash
# 1. Database (PostGIS + pgvector on :5432) and Redis (:6380)
docker compose up -d

# 2. Config
cp api/.env.example api/.env              # add ANTHROPIC_API_KEY
cp web/.env.example web/.env.local
cp pipeline/.env.example pipeline/.env

# 3. Install
cd api && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cd ..
cd pipeline && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cd ..
cd web && npm install && cd ..

# 4. Load city data and build tiles (whole city takes about an hour, resumable)
cd pipeline
.venv/bin/python -m ward_pipeline --area all
.venv/bin/python -m ward_pipeline.tiles
cd ..

# 5. Run
cd api && .venv/bin/uvicorn main:app --reload     # API on :8000
cd web && npm run dev                             # app on :3000
```

To try one neighbourhood first, use `--area 165` (Harbourfront-CityPlace)
instead of `--area all`.

Open http://localhost:3000. The main menu is at `/`, saved sessions at
`/sessions` (stored in your browser), and the map at `/map?session=<id>`.
`/status` shows API, database and Redis health.

## Data sources

- [City of Toronto Open Data](https://open.toronto.ca/): building
  footprints, parcels, address points, zoning, neighbourhoods, parks,
  heritage register, development applications, cycling network
- [TTC routes and schedules](https://open.toronto.ca/dataset/ttc-routes-and-schedules/) (GTFS)
- [Statistics Canada 2021 Census](https://www12.statcan.gc.ca/census-recensement/index-eng.cfm)
- [OpenStreetMap](https://www.openstreetmap.org/) via the
  [BBBike Toronto extract](https://download.bbbike.org/osm/bbbike/Toronto/)
- Residents' comments from City of Toronto planning staff reports
- Wikidata for landmark details (optional; set `WIKIDATA_CONTACT` in
  `pipeline/.env`)

## Lint

```bash
cd api && .venv/bin/ruff check . && .venv/bin/ruff format --check .
cd pipeline && .venv/bin/ruff check . && .venv/bin/ruff format --check .
cd web && npm run lint
```
