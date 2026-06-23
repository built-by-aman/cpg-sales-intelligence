"""FastAPI app factory.

`app` is the module-level instance uvicorn loads
(`uvicorn api.app:app --reload`). `create_app()` is also exported so
tests can spin up a fresh app per test if they prefer over
`dependency_overrides`.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import routes_health, routes_insights, routes_sales


def create_app() -> FastAPI:
    app = FastAPI(
        title="CPG Sales Intelligence API",
        version="0.1.0",
        description=(
            "Read-only API over the gold lakehouse marts + the champion "
            "forecast + LLM-narrated insights. The forecaster and the "
            "insights modules are imported, not subprocesses. All DuckDB "
            "connections are opened `read_only=True`."
        ),
    )

    # CORS — wide open for local + Streamlit UI. Tighten in production.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
        allow_credentials=False,
    )

    app.include_router(routes_health.router)
    app.include_router(routes_sales.router)
    app.include_router(routes_insights.router)

    return app


app = create_app()
