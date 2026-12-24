import csv
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import select

from wardbook.models import Country, open_database

COUNTRIES = Path("src/wardbook/countries.csv")


def test_each_country_has_one_zone(tmp_path):
    """Check the source rows and their exact distribution in SQLite."""
    sessions = open_database(tmp_path / "countries.db")
    with COUNTRIES.open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    expected = {row["Name"]: row["Zone"] for row in rows}
    assert len(rows) == len(expected) == 249
    with sessions() as session:
        countries = {c.Name: c.Zone for c in session.scalars(select(Country))}
    assert countries == expected
    assert Counter(countries.values()) == {"Zone 1": 57, "Zone 2": 118, "Zone 3": 74}


@pytest.mark.parametrize(
    ("zone", "names"),
    [
        ("Zone 1", ["United States", "Brazil"]),
        ("Zone 2", ["Egypt", "France", "Kenya", "Lebanon", "Syria", "Kosovo"]),
        (
            "Zone 3",
            [
                "Saudi Arabia",
                "United Arab Emirates",
                "Australia",
                "Taiwan",
                "Türkiye",
                "Iraq",
            ],
        ),
    ],
)
def test_country_lookups(tmp_path, zone, names):
    """Look up the expected zone for each named country."""
    sessions = open_database(tmp_path / "countries.db")
    with sessions() as session:
        for name in names:
            assert session.get(Country, name).Zone == zone, name


def test_reopening_updates_iraq_zone(tmp_path):
    """Apply a change from a second file to the existing database."""
    database = tmp_path / "countries.db"
    sessions = open_database(database)
    with sessions() as session:
        assert session.get(Country, "Iraq").Zone == "Zone 3"

    changed = tmp_path / "changed.csv"
    original = COUNTRIES.read_text(encoding="utf-8")
    changed.write_text(original.replace("Iraq,Zone 3", "Iraq,Zone 2"), encoding="utf-8")
    reopened = open_database(database, changed)
    with reopened() as session:
        assert session.get(Country, "Iraq").Zone == "Zone 2"


def test_zone_change_persists_in_original_file(tmp_path):
    """Read the updated zone from the same SQLite file independently."""
    database = tmp_path / "countries.db"
    open_database(database)
    changed = tmp_path / "changed.csv"
    original = COUNTRIES.read_text(encoding="utf-8")
    changed.write_text(original.replace("Iraq,Zone 3", "Iraq,Zone 2"), encoding="utf-8")
    with closing(sqlite3.connect(database)) as connection:
        query = "SELECT Zone FROM Country WHERE Name = 'Iraq'"
        assert connection.execute(query).fetchall() == [("Zone 3",)]
        open_database(database, changed)
        assert connection.execute(query).fetchall() == [("Zone 2",)]


def test_reopening_removes_countries_missing_from_file(tmp_path):
    """Keep the database list in sync when a country leaves the file."""
    database = tmp_path / "countries.db"
    open_database(database)
    changed = tmp_path / "changed.csv"
    original = COUNTRIES.read_text(encoding="utf-8")
    changed.write_text(original.replace("Iraq,Zone 3\n", ""), encoding="utf-8")
    reopened = open_database(database, changed)
    with reopened() as session:
        assert session.get(Country, "Iraq") is None
