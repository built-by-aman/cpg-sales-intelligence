"""Shared fixtures. The generator is run once per session into a tmp dir."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from data_gen import generate_all


@pytest.fixture(scope="session")
def raw_dir(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("data_raw")
    generate_all(output_dir=out)
    return out


@pytest.fixture(scope="session")
def pos_a(raw_dir: Path) -> pd.DataFrame:
    return pd.read_csv(raw_dir / "invoices_pos_a.csv")


@pytest.fixture(scope="session")
def pos_b(raw_dir: Path) -> pd.DataFrame:
    return pd.read_csv(raw_dir / "invoices_pos_b.csv")


@pytest.fixture(scope="session")
def pos_sellout(raw_dir: Path) -> pd.DataFrame:
    return pd.read_csv(raw_dir / "pos_sellout.csv")
