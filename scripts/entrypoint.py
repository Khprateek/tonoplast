#!/usr/bin/env python3
"""
Container Entrypoint for Tonoplast Community.

Delegates directly to `tonoplast.cli.serve_stack()` so Docker boots and
`tonoplast serve` share one unified FastAPI + React SPA + DuckDB startup path.
"""

from __future__ import annotations

import os

from tonoplast.cli import serve_stack


def main() -> None:
    raise SystemExit(
        serve_stack(
            data_dir=os.getenv("DATA_OUTPUT_DIR", "data/raw"),
            db_path=os.getenv("TONOPLAST_DB_PATH", "data/tonoplast_db.duckdb"),
        )
    )


if __name__ == "__main__":
    main()
