"""SQLite tables and session setup."""

import csv
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

COUNTRIES = Path(__file__).with_name("countries.csv")


class Base(DeclarativeBase):
    """Shared metadata for the database tables."""


class Country(Base):
    """A country and its support zone."""

    __tablename__ = "Country"

    Name: Mapped[str] = mapped_column(primary_key=True)
    Zone: Mapped[str]


def open_database(database: Path, country_file: Path = COUNTRIES) -> sessionmaker:
    """Create missing tables, refresh country zones and return a session factory."""
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with country_file.open(encoding="utf-8", newline="") as source:
        zones = {row["Name"]: row["Zone"] for row in csv.DictReader(source)}
    with sessions.begin() as session:
        for country in session.scalars(select(Country)):
            if country.Name in zones:
                country.Zone = zones.pop(country.Name)
            else:
                session.delete(country)
        session.add_all(Country(Name=name, Zone=zone) for name, zone in zones.items())
    return sessions
