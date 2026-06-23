"""CLI: `python -m api` launches uvicorn against the FastAPI app.

Defaults: bind 0.0.0.0:8000, no auto-reload (production-shaped). For dev
with reload: `uvicorn api.app:app --reload`.
"""

from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(prog="api")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true",
                        help="hot-reload on source changes (dev only)")
    args = parser.parse_args()

    import uvicorn
    uvicorn.run(
        "api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
