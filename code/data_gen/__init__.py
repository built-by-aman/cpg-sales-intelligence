"""Synthetic CPG sales data generator.

Public surface: `generate_all(output_dir=None, seed=None)`. The default writes
to `data/raw/` in the repo root.
"""

from .generate import generate_all

__all__ = ["generate_all"]
