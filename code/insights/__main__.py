"""CLI for manual / live testing of the insights module.

    python -m insights summarize [--region X] [--category Y] [--metric Z]
    python -m insights ask "Which region had the most sell-out revenue in 2025?"

Live calls hit OpenAI — set OPENAI_API_KEY first (`.env` is read at import).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from .insights import answer_question, summarize_trends


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(prog="insights")
    sub = parser.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("summarize", help="Narrate trends + forecast direction")
    s.add_argument("--region",   default=None)
    s.add_argument("--category", default=None)
    s.add_argument("--metric",   default=None, help="sell_in | sell_out")

    a = sub.add_parser("ask", help="Ask a natural-language question over gold")
    a.add_argument("question")

    args = parser.parse_args()

    try:
        if args.cmd == "summarize":
            out = summarize_trends({
                "metric_type": args.metric,
                "region":      args.region,
                "category":    args.category,
            })
            print(out["prose"])
            print("\n--- numbers_used (deterministic SQL context) ---")
            print(json.dumps(out["numbers_used"], indent=2, default=str))

        elif args.cmd == "ask":
            out = answer_question(args.question)
            print(out["answer"])
            print("\n--- generated_sql (validated, read-only) ---")
            print(out["generated_sql"])
            if out["guard_reason"]:
                print(f"\n--- guard_reason: {out['guard_reason']}")
            print("\n--- rows (first 20) ---")
            for row in out["rows"][:20]:
                print(row)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
