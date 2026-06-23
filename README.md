# cpg-sales-intelligence

CPG sales-intelligence skeleton — a medallion lakehouse over DuckDB feeding a
forecasting engine and an LLM-narrated analytics surface, exposed through a thin
FastAPI service and a Streamlit dashboard.

## Layout

```
cpg-sales-intelligence/
├── code/                    # Python source (import root)
│   ├── data_gen/            # synthetic CPG data generator → data/raw/
│   ├── ingestion/           # raw  → bronze
│   ├── transform/           # bronze → silver → gold (silver landed; gold next)
│   ├── forecasting/         # ML/stats numbers (sklearn / statsmodels)
│   ├── insights/            # LLM narration + text-to-SQL (Anthropic Claude)
│   ├── api/                 # FastAPI routers + services
│   ├── ui/                  # Streamlit client
│   └── tests/               # pytest suite
├── data/
│   ├── raw/                 # CSV landings (gitignored)
│   └── warehouse.duckdb     # one DuckDB file, schemas bronze/silver/gold (gitignored)
├── docs/
│   ├── design/design-doc.md
│   └── adr/                 # architecture decision records
├── logs/
│   ├── activity_log.md      # HUMAN-OWNED — Claude never writes here
│   └── build_log.md         # Claude's run log
├── .github/workflows/ci.yml
├── Dockerfile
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
| Forecasting    | scikit-learn, statsmodels                                           |
| LLM            | Anthropic Claude API                                                |
| API            | FastAPI + Pydantic                                                  |
| UI             | Streamlit + Plotly                                                  |
| Packaging / CI | Docker + GitHub Actions                                             |

## Quickstart

```bash
pip install -r requirements.txt
pip install -e .                 # makes `python -m <package>` work from anywhere
cp .env.example .env             # then open .env and paste your OPENAI_API_KEY

python -m data_gen               # generate raw CSVs            → data/raw/
python -m ingestion              # load bronze schema           → data/warehouse.duckdb
python -m transform              # build silver + gold schemas  → data/warehouse.duckdb
python -m forecasting            # backtest + write gold.forecast(_metrics) + .forecast_champion

# LLM-narrated insights (needs OPENAI_API_KEY in .env)
python -m insights summarize --region West --metric sell_in
python -m insights ask "Which region had the most sell-out revenue in 2025?"

# HTTP API (open /docs in a browser for Swagger UI)
uvicorn api.app:app --host 0.0.0.0 --port 8000
# or: python -m api --host 0.0.0.0 --port 8000

# Streamlit dashboard (in another terminal — needs the API running)
streamlit run code/ui/app.py
# API_BASE_URL env override:  API_BASE_URL=http://host:8000 streamlit run code/ui/app.py
# docker-compose to start both will land next.

pytest                           # run the test suite (145 tests; LLM is mocked, no live calls)
```

`OPENAI_API_KEY` is required only by `python -m insights …` — the data
pipeline + forecasting + the entire test suite (LLM calls are mocked)
work without it. `.env` is gitignored; `.env.example` is the committed
template.

The editable install (`pip install -e .`) is the conventional Python way to
make `python -m <package>` discover modules under `code/`. If you'd rather
not install, prepend the import path each time:

```bash
PYTHONPATH=code python -m ingestion        # macOS / Linux
$env:PYTHONPATH = "code"; python -m ingestion  # Windows PowerShell
```

The Docker image already sets `PYTHONPATH=/app/code`, so inside the container
`python -m <package>` just works.

See `docs/design/design-doc.md` for architecture and `docs/adr/` for the
recorded decisions (currently ADRs 0001–0004).
