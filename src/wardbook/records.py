"""Save customer profiles and their products."""

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from wardbook.models import Account, Asset, Country


class RecordError(Exception):
    """Explain which fields prevented a save."""

    def __init__(self, code: str, message: str, fields: list[str]):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields


@contextmanager
def _save(session: Session, message: str, fields: list[str]):
    """Reserve the SQLite writer before opening a rollback point for this save."""
    session.flush()  # Keep earlier edits in the caller's transaction.
    connection = session.connection()
    started = not connection.connection.driver_connection.in_transaction
    if started:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        with session.begin_nested():
            yield
    except IntegrityError as error:
        if started:
            connection.exec_driver_sql("ROLLBACK")
        if error.orig.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise RecordError("DUPLICATE_VALUE", message, fields) from None


def _check_profile(session: Session, fields: dict) -> None:
    """Check required fields and the country before editing the branch."""
    for field, label in (
        ("Name", "Customer name"),
        ("Site", "Branch name"),
        ("BillingCountry", "Country"),
        ("ContractEndDate__c", "Contract end date"),
    ):
        if fields.get(field) is None or not str(fields[field]).strip():
            raise RecordError(
                "REQUIRED_FIELD_MISSING", f"{label} is required.", [field]
            )

    end = fields["ContractEndDate__c"]
    if not isinstance(end, date) or isinstance(end, datetime):
        raise RecordError(
            "INVALID_FIELD", "Enter a valid contract end date.", ["ContractEndDate__c"]
        )

    country = fields["BillingCountry"]
    if session.get(Country, country) is None:
        raise RecordError(
            "INVALID_FIELD", "Choose a country from the list.", ["BillingCountry"]
        )


def save_account(
    session: Session, fields: dict, account: Account | None = None
) -> Account:
    """Save a new or corrected branch without committing the caller's transaction."""
    _check_profile(session, fields)
    name = " ".join(fields["Name"].split())
    site = " ".join(fields["Site"].split())
    message = "This customer already has a branch with that name."
    with _save(session, message, ["Name", "Site"]):
        if account is None:
            account = Account()
            session.add(account)
        else:
            old_name, old_site = account.Name, account.Site
            session.refresh(account, ["Name", "Site", "_branch_key"])
            if name == old_name:
                name = account.Name
            if site == old_site:
                site = account.Site
        account.Name = name
        account.Site = site
        account._branch_key = f"{name}\n{site}".casefold()
        account.BillingCountry = fields["BillingCountry"]
        account.ContractEndDate__c = fields["ContractEndDate__c"]
    return account


def _version(value: str | None) -> str | None:
    """Accept two to four numbers or an unknown version."""
    value = (value or "").strip()
    if value and not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", value):
        raise RecordError(
            "INVALID_FIELD", "A version looks like 5.0 or 5.0.3.1123", ["Version__c"]
        )
    return value or None


def add_asset(
    session: Session, account: Account, product: str, version: str | None
) -> Asset:
    """Add a product once per branch."""
    if product not in ("PACS", "RIS", "ERP"):
        raise RecordError("INVALID_FIELD", "Choose PACS, RIS or ERP.", ["Product__c"])
    asset = Asset(Product__c=product, Version__c=_version(version))
    with _save(session, "This branch already has that product.", ["Product__c"]):
        account.assets.append(asset)
    return asset


def change_version(session: Session, asset: Asset, version: str | None) -> Asset:
    """Correct or clear the installed version."""
    asset.Version__c = _version(version)
    session.flush()
    return asset


def remove_asset(session: Session, asset: Asset) -> None:
    """Remove an installed product from its branch."""
    account = session.get(Account, asset.AccountId)
    account.assets.remove(asset)
    session.flush()
