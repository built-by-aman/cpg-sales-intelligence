# cpg-sales-intelligence

CPG sales-intelligence skeleton — a medallion lakehouse over DuckDB feeding a
forecasting engine and an LLM-narrated analytics surface, exposed through a thin
FastAPI service and a Streamlit dashboard.

This repo is the **scaffold only**: structure, docs, logging, config, CI. No
application logic and no data are included in this commit.

## Layout

```
cpg-sales-intelligence/
├── code/                    # Python source (import root)
│   ├── data_gen/            # synthetic CPG data generator (later)
│   ├── ingestion/           # raw  → bronze
│   ├── transform/           # bronze → silver → gold
│   ├── forecasting/         # ML/stats numbers (sklearn / statsmodels)
│   ├── insights/            # LLM narration + text-to-SQL (Anthropic Claude)
│   ├── api/                 # FastAPI routers + services
│   ├── ui/                  # Streamlit client
│   └── tests/               # pytest suite
├── data/                    # medallion layout (contents gitignored)
│   ├── raw/  bronze/  silver/  gold/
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
| Lakehouse      | DuckDB (local stand-in for Databricks; medallion bronze/silver/gold)|
| Forecasting    | scikit-learn, statsmodels                                           |
| LLM            | Anthropic Claude API                                                |
| API            | FastAPI + Pydantic                                                  |
| UI             | Streamlit + Plotly                                                  |
| Packaging / CI | Docker + GitHub Actions                                             |

## Running the test scaffold

```bash
pip install -r requirements.txt
pytest
```

See `docs/design/design-doc.md` for architecture and `docs/adr/` for the
recorded decisions.
