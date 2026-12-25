"""Set up staff, app access and the optional demo."""

import os
import sys
from datetime import UTC, date, datetime, timedelta
from getpass import GetPassWarning, getpass
from pathlib import Path
from warnings import catch_warnings

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from wardbook.access import PRODUCTS, add_staff, new_token, validate_app, validate_staff
from wardbook.models import Account, Staff, open_database
from wardbook.records import (
    RecordError,
    _save,
    add_asset,
    create_case,
    save_account,
    update_case,
)


def next_year(today: date) -> date:
    """Use February 28 for a leap-day anniversary."""
    if (today.month, today.day) == (2, 29):
        today = today.replace(day=28)
    return today.replace(year=today.year + 1)


def _profiles(session: Session, today: date) -> dict[str, Account]:
    """Save the seven branches and index them by country."""
    branches = {}
    for name, site, country, users, assets in [
        (
            "Nile Crest Hospital",
            "Cairo",
            "Egypt",
            120,
            {"PACS": "5.0.3.1123", "RIS": "5.1.0.96"},
        ),
        (
            "Nile Crest Hospital",
            "Dubai",
            "United Arab Emirates",
            45,
            {"PACS": "4.2.7.880", "RIS": "4.1.2.310"},
        ),
        ("Clinique Beaulac", "Main", "France", 30, {"RIS": "5.1.0.96"}),
        (
            "Cedarfall General",
            "Main",
            "United States",
            80,
            {"PACS": "5.0.2.640", "RIS": "5.0.1.77", "ERP": "4.3.1.205"},
        ),
        ("Harborlight Clinic", "Beirut", "Lebanon", None, {"PACS": None}),
        ("Acacia Plains Hospital", "Main", "Kenya", 12, {"PACS": "3.8.9.200"}),
        ("Old Quay Radiology", "Perth", "Australia", 15, {"PACS": "5.0.1.900"}),
    ]:
        end = today - timedelta(days=30) if country == "Australia" else next_year(today)
        fields = {
            "Name": name,
            "Site": site,
            "BillingCountry": country,
            "ContractEndDate__c": end,
            "ConcurrentUsers__c": users,
        }
        branch = save_account(session, fields)
        for product, version in assets.items():
            add_asset(session, branch, product, version)
        branches[country] = branch
    return branches


def _tickets(session: Session, branches: dict[str, Account]) -> None:
    """Report three invented problems in their original chat languages."""

    def report(country, product, **fields):
        """Copy the version installed on the day of the chat."""
        branch = branches[country]
        asset = next(a for a in branch.assets if a.Product__c == product)
        return create_case(
            session,
            dict(
                AccountId=branch.Id,
                Product__c=product,
                ProductVersion__c=asset.Version__c,
                Type="Problem",
                EscalationReason__c="not_grounded",
                EscalationKey__c=f"demo-{product}",
                **fields,
            ),
        )

    report(
        "Lebanon",
        "PACS",
        SuppliedName="ريما نادر",
        SuppliedEmail="rima@harborlight.example",
        Subject="Viewer closes by itself",
        Language__c="ar",
        Description="يغلق عارض الصور عند فتح أي دراسة على جهاز واحد، حتى بعد إعادة تشغيله.",
        Transcript__c="ريما: كل ما افتح دراسة بيسكّر العارض لحاله.\nالدعم: عم تصير على كل الأجهزة؟\nريما: بس على جهاز الاستقبال، حتى بعد ما أعدت تشغيله.",
    )
    dubai = report(
        "United Arab Emirates",
        "RIS",
        SuppliedName="Dana Noor",
        SuppliedEmail="dana@nilecrest.example",
        Subject="Worklist shows yesterday's patients",
        Language__c="en",
        Description="Both reception desks still see yesterday’s bookings with Today selected.",
        Transcript__c="Dana: Today’s list still shows yesterday’s bookings.\nSupport: Does refreshing the date filter help?\nDana: No, I tried it on both desks.",
    )
    update_case(session, dubai, "In progress", dubai.Type, None)
    main = report(
        "United States",
        "ERP",
        SuppliedName="Robin Vale",
        SuppliedEmail="robin@cedarfall.example",
        Subject="Invoice export stops at page 2",
        Language__c="en",
        Description="The invoice preview has six pages but the PDF ends after page two.",
        Transcript__c="Robin: I only get two pages in the invoice PDF.\nSupport: How many pages are in the preview?\nRobin: All six are there.",
    )
    update_case(
        session,
        main,
        "Closed",
        main.Type,
        "Cleared the saved page range of 1–2 and verified that all six pages exported.",
    )


def load_demo(session: Session, password: str) -> None:
    """Reserve the writer before checking for customers and save one batch."""
    with _save(session, "WardBook already has customers", []):
        if session.scalar(select(Account.Id).limit(1)) is not None:
            raise ValueError("WardBook already has customers")
        if session.scalar(select(Staff.username).limit(1)) is not None:
            raise ValueError("WardBook already has staff accounts")
        add_staff(session, "manager", password)
        branches = _profiles(session, datetime.now(UTC).date())
        _tickets(session, branches)
        for product in PRODUCTS:
            for zone in ("1", "2", "3"):
                add_staff(session, product.lower() + zone, password, product, zone)


def _password() -> str:
    """Hide terminal input and accept redirected input without echo."""
    if sys.stdin.isatty():
        with catch_warnings(action="error", category=GetPassWarning):
            return getpass()
    message = "Enter the password as one line of valid text."
    try:
        password = sys.stdin.buffer.read().decode()
    except UnicodeDecodeError:
        raise ValueError(message) from None
    if password.endswith("\n"):
        password = password[:-1].removesuffix("\r")
    if "\n" in password or "\r" in password:
        raise ValueError(message)
    return password


def _validate(args: list[str]) -> None:
    """Reject invalid arguments before opening storage or prompting."""
    match args:
        case ["new-token", app]:
            validate_app(app)
        case ["demo"] | ["serve"]:
            return
        case ["add-staff", username, "all"]:
            validate_staff(username, None, None)
        case ["add-staff", username, product, zone]:
            validate_staff(username, product, zone)
        case _:
            raise ValueError(
                "Use add-staff, new-token, demo or serve with the arguments in the README."
            )


def main() -> None:
    """Print a new token only after the transaction commits."""
    args = sys.argv[1:]
    try:
        _validate(args)
        folder = Path(os.getenv("WARDBOOK_DATA") or "data")
        if args == ["serve"]:
            import uvicorn

            from wardbook.web import create_app

            uvicorn.run(
                create_app(folder),
                host="0.0.0.0",
                port=8001,
                access_log=False,
                timeout_graceful_shutdown=5,
            )
            return
        sessions = open_database(folder / "wardbook.db")
        with sessions.begin() as session:
            if args[0] == "new-token":
                token = new_token(session, args[1])
            elif args[0] == "demo":
                load_demo(session, _password())
            else:
                team = args[2:] if len(args) == 4 else []
                add_staff(session, args[1], _password(), *team)
    except (RecordError, ValueError) as error:
        sys.exit(str(error))
    except GetPassWarning:
        sys.exit("Use a terminal that can hide the password.")
    except EOFError, KeyboardInterrupt:
        sys.exit("Setup cancelled.")
    except OSError, SQLAlchemyError:
        sys.exit("Could not open or save the WardBook database.")
    if args[0] == "new-token":
        try:
            line = (token + "\n").encode()
            if os.write(1, line) != len(line):
                raise OSError
        except OSError:
            sys.exit("Run new-token again because the token could not be displayed.")
