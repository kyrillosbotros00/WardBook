"""Save customer profiles, products and support tickets."""

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from wardbook.models import Account, Asset, Case, Country

MAX_ERROR_NAME = 60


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
    database = connection.connection.driver_connection
    started = not database.in_transaction
    try:
        if started:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        with session.begin_nested():
            yield
    except BaseException as error:
        if started:
            database.rollback()
        if (
            isinstance(error, IntegrityError)
            and getattr(error.orig, "sqlite_errorcode", None)
            == sqlite3.SQLITE_CONSTRAINT_UNIQUE
        ):
            raise RecordError("DUPLICATE_VALUE", message, fields) from None
        raise


def _apply_edits(session: Session, record: Account | Case, values: dict) -> None:
    """Apply only the caller's changes to the latest stored row."""
    changes = {
        field: value
        for field, value in values.items()
        if getattr(record, field) != value
    }
    session.refresh(record)
    for field, value in changes.items():
        setattr(record, field, value)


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


def _concurrent_users(value) -> int | None:
    """Accept a count from a caller or plain digits from the form."""
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        value = value.lstrip("0") or "0"
        if re.fullmatch(r"[0-9]{1,7}", value):
            value = int(value)
    if value is None or (type(value) is int and 1 <= value <= 1_000_000):
        return value
    raise RecordError(
        "INVALID_FIELD",
        "Enter a whole number from 1 to 1,000,000.",
        ["ConcurrentUsers__c"],
    )


def save_account(
    session: Session, fields: dict, account: Account | None = None
) -> Account:
    """Save a new or corrected branch without committing the caller's transaction."""
    _check_profile(session, fields)
    values = {
        "Name": " ".join(fields["Name"].split()),
        "Site": " ".join(fields["Site"].split()),
        "BillingCountry": fields["BillingCountry"],
        "ContractEndDate__c": fields["ContractEndDate__c"],
    }
    if "ConcurrentUsers__c" in fields:
        values["ConcurrentUsers__c"] = _concurrent_users(fields["ConcurrentUsers__c"])
    message = "This customer already has a branch with that name."
    with _save(session, message, ["Name", "Site"]):
        if account is None:
            account = Account(**values)
            session.add(account)
        else:
            _apply_edits(session, account, values)
        account._branch_key = f"{account.Name}\n{account.Site}".casefold()
    return account


def _version(value: str | None, field: str = "Version__c") -> str | None:
    """Accept two to four numbers or an unknown version."""
    value = (value or "").strip()
    if value and not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", value):
        label = "A version" if field == "Version__c" else field
        raise RecordError(
            "INVALID_FIELD", f"{label} looks like 5.0 or 5.0.3.1123", [field]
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


_READ_ONLY = {"Id", "CaseNumber", "CreatedDate", "Status", "Resolution__c"}
_TYPES = ("Question", "Problem")
CASE_CHOICES = {
    "Zone__c": ("Zone 1", "Zone 2", "Zone 3"),
    "Product__c": ("PACS", "RIS", "ERP"),
    "Type": _TYPES,
    "OriginalType__c": _TYPES,
    "Status": ("Open", "In progress", "Closed"),
}


MAX_TEXT_LINES = 2000
SHORT_TEXT = 255
CASE_LENGTHS = {
    "AccountId": 18,
    "SuppliedName": 80,
    "SuppliedEmail": 80,
    "Subject": SHORT_TEXT,
    "Description": 32_000,
    "Transcript__c": 131_072,
    "ProductVersion__c": SHORT_TEXT,
    "EscalationReason__c": SHORT_TEXT,
    "EscalationKey__c": SHORT_TEXT,
    "Language__c": SHORT_TEXT,
}


def _check_text(field: str, value: str, label: str | None = None) -> None:
    """Check a ticket value before passing it to SQLite."""
    label = label or field
    if not isinstance(value, str):
        raise RecordError("INVALID_FIELD", f"Enter text for {label}.", [field])
    limit = CASE_LENGTHS.get(field)
    if limit is not None and len(value) > limit:
        raise RecordError(
            "INVALID_FIELD", f"{field} allows at most {limit} characters.", [field]
        )
    if (
        field in ("Description", "Transcript__c")
        and len(re.findall(r"\r\n?|\n", value)) >= MAX_TEXT_LINES
    ):
        raise RecordError(
            "INVALID_FIELD",
            f"{field} allows at most {MAX_TEXT_LINES} lines.",
            [field],
        )
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise RecordError(
            "INVALID_FIELD",
            f"{label} contains a character that cannot be saved.",
            [field],
        ) from None
    if field in CASE_CHOICES and value not in CASE_CHOICES[field]:
        choices = ", ".join(CASE_CHOICES[field])
        raise RecordError(
            "INVALID_FIELD", f"Choose one of these for {label}: {choices}.", [field]
        )


def _check_case_fields(fields: dict) -> None:
    """Check field names and required values before looking up the branch."""
    for field in fields:
        if field in _READ_ONLY:
            raise RecordError(
                "INSUFFICIENT_ACCESS_OR_READONLY",
                f"You cannot set {field} on a new ticket.",
                [field],
            )
        if field not in Case.__table__.columns:
            field = field[:MAX_ERROR_NAME]
            raise RecordError(
                "INVALID_FIELD", f"There is no ticket field named {field}.", [field]
            )
    for field in ("AccountId", "Product__c", "Subject"):
        value = fields.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise RecordError(
                "REQUIRED_FIELD_MISSING", f"{field} is required.", [field]
            )


def _case_values(fields: dict) -> dict:
    """Validate agent fields and keep the original classification."""
    _check_case_fields(fields)
    values = {field: value for field, value in fields.items() if value is not None}
    for field, value in values.items():
        _check_text(field, value)

    values.setdefault("OriginalType__c", values.get("Type"))
    if not (values.get("EscalationKey__c") or "").strip():
        values["EscalationKey__c"] = None
    values["ProductVersion__c"] = _version(
        values.get("ProductVersion__c"), "ProductVersion__c"
    )
    return values


def create_case(session: Session, fields: dict) -> Case:
    """Assign the next number while holding the SQLite writer."""
    values = _case_values(fields)
    with _save(
        session, "A ticket already uses this EscalationKey__c.", ["EscalationKey__c"]
    ):
        account = session.get(Account, values["AccountId"], populate_existing=True)
        if account is None:
            raise RecordError(
                "INVALID_FIELD",
                "Choose an existing branch for AccountId.",
                ["AccountId"],
            )
        last = session.scalar(select(func.max(cast(Case.CaseNumber, Integer))))
        case = Case(**values, account=account, CaseNumber=f"{(last or 1000) + 1:08d}")
        session.add(case)
    return case


def update_case(
    session: Session, case: Case, status: str, type: str | None, resolution: str | None
) -> Case:
    """Merge staff edits with the latest ticket before checking closure."""
    _check_text("Status", status)
    if type is not None:
        _check_text("Type", type)
    if resolution is not None:
        _check_text("Resolution__c", resolution, "Resolution")
    if not (resolution or "").strip():
        resolution = None

    with _save(session, "", []):
        if case.Status == "Closed" and status != "Closed" and resolution is None:
            resolution = case.Resolution__c
        values = {"Status": status, "Type": type, "Resolution__c": resolution}
        _apply_edits(session, case, values)
        if case.Status == "Closed" and not (case.Resolution__c or "").strip():
            raise RecordError(
                "REQUIRED_FIELD_MISSING",
                "Enter Resolution before closing the ticket.",
                ["Resolution__c"],
            )
    return case


def list_cases(
    session: Session,
    product: str | None = None,
    zone: str | None = None,
    status: str | None = None,
) -> list[Case]:
    """List matching tickets newest first using the current branch zones."""
    query = (
        case_query(product, zone, status)
        .options(joinedload(Case.account))
        .execution_options(populate_existing=True)
    )
    return session.scalars(query).all()


def case_query(product=None, zone=None, status=None):
    """Share ticket filters and ordering across full records and staff lists."""
    for field, value in (
        ("Product__c", product),
        ("Zone__c", zone),
        ("Status", status),
    ):
        if value is not None:
            _check_text(field, value)
    query = select(Case)
    if product is not None:
        query = query.where(Case.Product__c == product)
    if zone is not None:
        query = query.join(Case.account).join(Country).where(Country.Zone == zone)
    if status is not None:
        query = query.where(Case.Status == status)
    return query.order_by(Case.CreatedDate.desc(), Case.CaseNumber.desc())
