import csv
import os
from datetime import date
from pathlib import Path

import pytest

from app import files
from app.engine.houses import build
from app.engine.rules import clean_rows

DATA = Path(__file__).parent.parent / "data"
TODAY = date(2026, 12, 23)
GOOD = {"address": "12 Oak St", "city": "Dallas", "state": "TX", "zip": "75201", "property_type": "Duplex", "beds": "3",
        "baths": "2", "sqft": "1500", "year_built": "1990", "lot_sqft": "6000", "list_price": "200000",
        "arv_estimate": "300000", "repair_estimate": "20000", "rent_estimate_monthly": "1900", "days_listed": "5",
        "status": "New", "source": "Partner Feed", "listed_date": "2026-12-01"}


@pytest.fixture
def clean():
    """Clean rows built from a good listing with some values changed."""
    def make(*changes, import_id=1):
        return clean_rows(import_id, [(n + 2, GOOD | c) for n, c in enumerate(changes)], TODAY)
    return make


@pytest.fixture(scope="session")
def messy():
    rows, _ = files.read_csv((DATA / "messy-properties.csv").read_bytes())
    return build(clean_rows(1, rows, TODAY), [])


@pytest.fixture(scope="session")
def reference():
    return {f"{r['address']}, {r['city']}, {r['state']}": r for r in csv.DictReader(open(DATA / "properties.csv"))}


@pytest.fixture
def site(monkeypatch):
    """The real app on an empty test database. Set TEST_DATABASE_URL to run these."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    monkeypatch.setenv("DATABASE_URL", url)
    from fastapi.testclient import TestClient

    from app import store
    from app.main import app
    with store.connect() as db:
        db.execute("TRUNCATE raw_rows, imports, decisions, activity RESTART IDENTITY")
    store._cache.clear()
    return TestClient(app)
