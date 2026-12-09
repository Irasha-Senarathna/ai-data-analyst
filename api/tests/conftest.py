"""Shared fixtures for api/tests. `api/tests` is a separate pytest root from `tests/`
(see pyproject.toml's testpaths), so it needs its own copy of the fixture-warehouse fixture
defined in tests/conftest.py — same recipe, same synthetic data."""

from pathlib import Path

import pytest

from pipeline.build import build_warehouse
from tests.fixtures.synthetic import generate, write_csvs


@pytest.fixture(scope="session")
def fixture_warehouse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A warehouse built from synthetic Olist-shaped data by the real pipeline code."""
    root = tmp_path_factory.mktemp("api-warehouse")
    data = generate()
    csvs = write_csvs(data, root / "csv")
    warehouse = root / "warehouse.duckdb"
    build_warehouse(warehouse, csvs, data.weather)
    return warehouse
