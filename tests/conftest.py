"""Shared profile and database fixtures."""

from datetime import UTC, datetime

import pytest

from wardbook.models import open_database
from wardbook.records import save_account


@pytest.fixture
def sessions(tmp_path):
    """Open a fresh SQLite file for each test."""
    return open_database(tmp_path / "records.db")


@pytest.fixture
def session(sessions):
    """Close the session after the test."""
    with sessions() as session:
        yield session


@pytest.fixture
def fields():
    """Start with a complete Cairo profile."""
    return {
        "Name": "Nile Crest Hospital",
        "Site": "Cairo",
        "BillingCountry": "Egypt",
        "ContractEndDate__c": datetime.now(UTC).date(),
    }


@pytest.fixture
def cairo(session, fields):
    """Save the Cairo branch."""
    return save_account(session, fields)
