# cpg-sales-intelligence

CPG sales-intelligence skeleton — a medallion lakehouse over DuckDB feeding a
forecasting engine and an LLM-narrated analytics surface, exposed through a thin
FastAPI service and a Streamlit dashboard.

## Quickstart (one command, no Docker)

Python 3.11+ required. From a fresh clone:

```bash
git clone <this-repo> && cd cpg-sales-intelligence

# first run — installs deps, builds the warehouse, then launches API + UI
python run.py --install

# thereafter, just:
python run.py
```

`run.py` bootstraps `.env` from `.env.example`, installs deps (with
`--install`), builds `data/warehouse.duckdb` if missing, starts the API
on `:8000` + the dashboard on `:8501`, polls `/health` until the API is
up, and opens your browser at the dashboard. Ctrl+C tears both
processes down cleanly.

For the **Narrate** and **Ask** dashboard tabs you'll need an OpenAI
key — open `.env` and paste your key into `OPENAI_API_KEY=`. Every
other tab (sales / forecast / gap) works without it. `.env` is
gitignored; `.env.example` is the committed template.

Flags:

```
python run.py --install        # first run: pip install -r requirements.txt + pip install -e .
python run.py --rebuild        # force-rebuild data/warehouse.duckdb
python run.py --no-browser     # don't auto-open the dashboard
python run.py --api-port 9000 --ui-port 9501
```

If `python run.py` complains about missing deps, it'll tell you exactly
which package and remind you to run `python run.py --install`.

Then open:

- **Streamlit UI:**  http://localhost:8501
- **OpenAPI / Swagger:** http://localhost:8000/docs

## Quickstart (Docker)

```bash
git clone <this-repo> && cd cpg-sales-intelligence
cp .env.example .env             # then edit .env and paste your OPENAI_API_KEY
docker compose up --build
```

`docker compose up` brings up three services backed by one shared
`warehouse` volume:

| Service    | Purpose                                                                     |
|------------|-----------------------------------------------------------------------------|
| `pipeline` | one-shot — runs `python -m pipeline` (data_gen → bronze → silver → gold → forecasting), writes `/data/warehouse.duckdb`, exits |
| `api`      | starts after `pipeline` succeeds — uvicorn on `:8000`, mounts the warehouse volume **read-only** |
| `ui`       | starts after `api` is healthy — Streamlit on `:8501`, points at `http://api:8000` over the compose network |

## Local-dev path (manual, without `run.py` or Docker)

```bash
pip install -r requirements.txt
pip install -e .                 # makes `python -m <package>` work from anywhere
cp .env.example .env             # then edit .env and paste your OPENAI_API_KEY

python -m pipeline               # one-shot: data_gen → bronze → silver → gold → forecasting

# Terminal A
uvicorn api.app:app --host 0.0.0.0 --port 8000
# Terminal B
streamlit run code/ui/app.py

pytest                           # run the test suite (168 tests; LLM is mocked, no live calls)
```

`OPENAI_API_KEY` is only required by `python -m insights …` and the
`/insights/*` API routes — the data pipeline, forecasting, sales endpoints,
and the entire test suite (LLM calls are mocked) work without it.

If `python -m <package>` complains "No module named X" from the editable
install path, the conventional alternative is to prepend `PYTHONPATH=code`
(macOS / Linux) or `$env:PYTHONPATH = "code"` (Windows PowerShell). The
Docker image and `run.py` both set `PYTHONPATH` for you.

## Layout

```
cpg-sales-intelligence/
├── run.py                   # one-command launcher (no Docker)
├── code/                    # Python source (import root)
│   ├── pipeline/            # end-to-end orchestrator (python -m pipeline)
│   ├── data_gen/            # synthetic CPG data generator → data/raw/
│   ├── ingestion/           # raw  → bronze
│   ├── transform/           # bronze → silver → gold
│   ├── forecasting/         # ML/stats numbers + champion-by-MAPE per series
│   ├── insights/            # LLM narration + guarded text-to-SQL (OpenAI)
│   ├── api/                 # FastAPI thin routers
│   ├── ui/                  # Streamlit thin client
│   └── tests/               # pytest suite
├── data/
│   ├── raw/                 # CSV landings (gitignored)
│   └── warehouse.duckdb     # one DuckDB file, schemas bronze/silver/gold (gitignored)
├── docs/
│   ├── design/design-doc.md
│   ├── adr/                 # architecture decision records (0001–0004)
│   └── extension-points.md  # consolidated map of seams the next team will touch
├── logs/
│   ├── activity_log.md      # HUMAN-OWNED — Claude never writes here
│   └── build_log.md         # Claude's run log
├── .github/workflows/ci.yml
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt
├── CLAUDE.md
└── README.md
```

## Stack

| Concern        | Choice                                                              |
|----------------|---------------------------------------------------------------------|
| Language       | Python 3.11+                                                        |
| Lakehouse      | DuckDB single file (local stand-in for Databricks; bronze/silver/gold schemas) |
| Forecasting    | scikit-learn, statsmodels (seasonal-naive + pooled LinReg, champion-by-MAPE) |
| LLM            | OpenAI (gpt-4o-mini default), guarded text-to-SQL via sqlglot       |
| API            | FastAPI + Pydantic                                                  |
| UI             | Streamlit + Plotly                                                  |
| Packaging / CI | Docker + docker-compose + GitHub Actions                            |

See `docs/design/design-doc.md` for the architecture in detail,
`docs/adr/` for the recorded decisions, and `docs/extension-points.md`
for the consolidated map of "swap X for Y when the constraint changes".
