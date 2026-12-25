"""SQLite tables and session setup."""

import csv
import secrets
import string
from datetime import UTC, date, datetime
from pathlib import Path
from stat import S_IWOTH

from sqlalchemy import (
    URL,
    ForeignKey,
    String,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    select,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    object_session,
    relationship,
    sessionmaker,
)

COUNTRIES = Path(__file__).with_name("countries.csv")


class Base(DeclarativeBase):
    """Shared metadata for the database tables."""


class Country(Base):
    """A country and its support zone."""

    __tablename__ = "Country"

    Name: Mapped[str] = mapped_column(primary_key=True)
    Zone: Mapped[str]


def _create_folder(folder: Path) -> None:
    """Apply owner-only permissions to each missing directory."""
    if not folder.exists():
        _create_folder(folder.parent)
        folder.mkdir(mode=0o700, exist_ok=True)


def _private_storage(database: Path) -> None:
    """Create private storage and tighten files from earlier installations."""
    _create_folder(database.parent)
    if database.parent.stat().st_mode & S_IWOTH:
        raise ValueError("Choose a private folder for WardBook data.")
    files = [
        database.with_name(database.name + suffix)
        for suffix in ("", "-journal", "-wal", "-shm")
    ]
    if any(path.is_symlink() for path in files):
        raise ValueError("Choose a private folder without database file links.")
    if not database.exists():
        database.touch(mode=0o600)
    for path in files:
        try:
            path.chmod(0o600, follow_symlinks=False)
        except FileNotFoundError:
            pass


def _register_collation(connection, record):
    """Compare Unicode text consistently on every SQLite connection."""

    def compare(left, right):
        """Order case-folded strings by code point."""
        left, right = left.casefold(), right.casefold()
        return (left > right) - (left < right)

    connection.create_collation("UNICODE_NOCASE", compare)


def open_database(database: Path, country_file: Path = COUNTRIES) -> sessionmaker:
    """Create missing tables, refresh country zones and return a session factory."""
    database = database.parent.resolve() / database.name
    _private_storage(database)
    url = URL.create("sqlite", database=str(database))
    engine = create_engine(url, hide_parameters=True)
    event.listen(engine, "connect", _register_collation)
    with country_file.open(encoding="utf-8", newline="") as source:
        zones = {row["Name"]: row["Zone"] for row in csv.DictReader(source)}
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        connection = session.connection()
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(connection)
        columns = inspect(connection).get_columns("Account")
        if not any(column["name"] == "ConcurrentUsers__c" for column in columns):
            connection.exec_driver_sql(
                "ALTER TABLE Account ADD COLUMN ConcurrentUsers__c INTEGER"
            )
        for country in session.scalars(select(Country)):
            if country.Name in zones:
                country.Zone = zones.pop(country.Name)
            else:
                session.delete(country)
        session.add_all(Country(Name=name, Zone=zone) for name, zone in zones.items())
    return sessions


def _new_id() -> str:
    """Generate an opaque record identifier."""
    return "".join(
        secrets.choice(string.ascii_letters + string.digits) for _ in range(18)
    )


class Asset(Base):
    """One product installed at a branch."""

    __tablename__ = "Asset"
    __table_args__ = (UniqueConstraint("AccountId", "Product__c"),)

    Id: Mapped[str] = mapped_column(primary_key=True, default=_new_id)
    CreatedDate: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    AccountId: Mapped[str] = mapped_column(ForeignKey("Account.Id"))
    Product__c: Mapped[str]
    Version__c: Mapped[str | None]


class Account(Base):
    """One branch of a customer."""

    __tablename__ = "Account"

    Id: Mapped[str] = mapped_column(primary_key=True, default=_new_id)
    CreatedDate: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    Name: Mapped[str]
    Site: Mapped[str]
    _branch_key: Mapped[str] = mapped_column(unique=True)
    BillingCountry: Mapped[str] = mapped_column(ForeignKey("Country.Name"))
    ContractEndDate__c: Mapped[date]
    ConcurrentUsers__c: Mapped[int | None]
    assets: Mapped[list[Asset]] = relationship(cascade="all, delete-orphan")

    @property
    def Zone__c(self) -> str:
        """Look up the current zone for this country."""
        return object_session(self).get(Country, self.BillingCountry).Zone

    @property
    def ContractActive__c(self) -> bool:
        """Include the last UTC day of the contract."""
        return self.ContractEndDate__c >= datetime.now(UTC).date()


class Case(Base):
    """A support ticket linked to the branch that reported it."""

    __tablename__ = "Case"

    Id: Mapped[str] = mapped_column(primary_key=True, default=_new_id)
    CreatedDate: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    CaseNumber: Mapped[str] = mapped_column(unique=True)
    Status: Mapped[str] = mapped_column(default="Open")
    AccountId: Mapped[str] = mapped_column(ForeignKey("Account.Id"))
    account: Mapped[Account] = relationship()
    SuppliedName: Mapped[str | None]
    SuppliedEmail: Mapped[str | None]
    Product__c: Mapped[str]
    ProductVersion__c: Mapped[str | None]
    Subject: Mapped[str]
    Description: Mapped[str | None]
    Transcript__c: Mapped[str | None]
    Type: Mapped[str | None]
    OriginalType__c: Mapped[str | None]
    EscalationReason__c: Mapped[str | None]
    EscalationKey__c: Mapped[str | None] = mapped_column(
        String(collation="UNICODE_NOCASE"), unique=True
    )
    Language__c: Mapped[str | None]
    Resolution__c: Mapped[str | None]

    @property
    def team(self) -> str:
        """Route the ticket using the branch's current country."""
        zone = select(Country.Zone).join(Account).where(Account.Id == self.AccountId)
        return f"{self.Product__c} · {object_session(self).scalar(zone)}"


class Staff(Base):
    """A staff login with both filters unset for all teams."""

    __tablename__ = "Staff"

    username: Mapped[str] = mapped_column(primary_key=True)
    password_hash: Mapped[str]
    product: Mapped[str | None]
    zone: Mapped[str | None]


class AppToken(Base):
    """One current token digest per connected app."""

    __tablename__ = "AppToken"

    app: Mapped[str] = mapped_column(primary_key=True)
    token_hash: Mapped[str]
