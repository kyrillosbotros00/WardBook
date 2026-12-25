"""Exercise setup commands and authentication against real database files."""

import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from threading import Barrier

import pytest
from argon2 import PasswordHasher
from sqlalchemy import inspect, select

from wardbook.access import check_password, check_token, new_token
from wardbook.models import (
    Account,
    AppToken,
    Asset,
    Case,
    Country,
    Staff,
    open_database,
)
from wardbook.records import RecordError
from wardbook.setup import load_demo, next_year


def command(folder, *args, password=None, error=None):
    """Run the installed command with isolated storage and private input."""
    result = subprocess.run(
        ["wardbook", *args],
        env=dict(os.environ, WARDBOOK_DATA=str(folder)),
        check=False,
        input=password + "\n" if password is not None else "",
        capture_output=True,
        text=True,
    )
    if password:
        assert all(password not in stream for stream in (result.stdout, result.stderr))
    if error:
        assert result.returncode != 0
        assert result.stderr.splitlines() == [error]
        assert not result.stdout
    else:
        assert result.returncode == 0
        assert not result.stderr
    return result.stdout.strip()


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """Load one demo for all read-only checks."""
    folder = tmp_path_factory.mktemp("demo") / "nested"
    password = secrets.token_urlsafe()
    command(folder, "demo", password=password)
    database = folder / "wardbook.db"
    assert database.is_file()
    return open_database(database), password, database


def test_demo_profiles(demo):
    """Check every branch, installed version and contract date."""
    sessions, _, _ = demo
    with sessions() as session:
        profiles = session.scalars(select(Account)).all()
        assert len(profiles) == 7
        assert {
            (a.Name, a.Site, a.BillingCountry): {
                p.Product__c: p.Version__c for p in a.assets
            }
            for a in profiles
        } == {
            ("Nile Crest Hospital", "Cairo", "Egypt"): {
                "PACS": "5.0.3.1123",
                "RIS": "5.1.0.96",
            },
            ("Nile Crest Hospital", "Dubai", "United Arab Emirates"): {
                "PACS": "4.2.7.880",
                "RIS": "4.1.2.310",
            },
            ("Clinique Beaulac", "Main", "France"): {"RIS": "5.1.0.96"},
            ("Cedarfall General", "Main", "United States"): {
                "PACS": "5.0.2.640",
                "RIS": "5.0.1.77",
                "ERP": "4.3.1.205",
            },
            ("Harborlight Clinic", "Beirut", "Lebanon"): {"PACS": None},
            ("Acacia Plains Hospital", "Main", "Kenya"): {"PACS": "3.8.9.200"},
            ("Old Quay Radiology", "Perth", "Australia"): {"PACS": "5.0.1.900"},
        }
        today = datetime.now(UTC).date()
        for a in profiles:
            end = today - timedelta(days=30) if a.Site == "Perth" else next_year(today)
            assert a.ContractEndDate__c == end


def test_contract_anniversary():
    """Keep the calendar date across leap years and clamp leap day."""
    assert next_year(date(2023, 7, 1)) == date(2024, 7, 1)
    assert next_year(date(2024, 2, 29)) == date(2025, 2, 28)


def test_demo_staff(demo):
    """Provide nine teams and a manager with independently salted hashes."""
    sessions, password, _ = demo
    with sessions() as session:
        staff = session.scalars(select(Staff)).all()
        expected = {
            f"{p.lower()}{z}": (p, f"Zone {z}")
            for p in ("PACS", "RIS", "ERP")
            for z in range(1, 4)
        }
        expected["manager"] = (None, None)
        assert {s.username: (s.product, s.zone) for s in staff} == expected
        assert len({s.password_hash for s in staff}) == 10
        assert check_password(session, "manager", password).product is None


def test_shared_demo_password(demo):
    """Every demo login accepts the password entered at setup."""
    sessions, password, _ = demo
    with sessions() as session:
        for username in session.scalars(select(Staff.username)):
            assert check_password(session, username, password).username == username


def test_demo_password_absent_from_file(demo):
    """Check the demo database for the shared password."""
    _, password, database = demo
    found = password.encode() in database.read_bytes()
    assert not found


def test_dubai_chat_is_in_english(demo):
    """Check the conversation itself independently of the language tag."""
    sessions, _, _ = demo
    with sessions() as session:
        chat = session.scalar(select(Case.Transcript__c).where(Case.Product__c == "RIS"))
        assert "yesterday" in chat.lower()


def test_demo_tickets(demo):
    """Check ticket order, branches, status, team and chat content."""
    sessions, _, _ = demo
    with sessions() as session:
        tickets = session.scalars(select(Case).order_by(Case.CaseNumber)).all()
        assert [
            (
                c.account.Name,
                c.account.Site,
                c.Subject,
                c.Status,
                c.team,
                c.ProductVersion__c,
                c.Language__c,
            )
            for c in tickets
        ] == [
            (
                "Harborlight Clinic",
                "Beirut",
                "Viewer closes by itself",
                "Open",
                "PACS · Zone 2",
                None,
                "ar",
            ),
            (
                "Nile Crest Hospital",
                "Dubai",
                "Worklist shows yesterday's patients",
                "In progress",
                "RIS · Zone 3",
                "4.1.2.310",
                "en",
            ),
            (
                "Cedarfall General",
                "Main",
                "Invoice export stops at page 2",
                "Closed",
                "ERP · Zone 1",
                "4.3.1.205",
                "en",
            ),
        ]
        assert tickets[-1].Resolution__c
        assert any("ء" <= ch <= "ي" for ch in tickets[0].Transcript__c)
        for case in tickets:
            assert case.Description and len(case.Transcript__c.splitlines()) >= 2
            assert case.SuppliedEmail.endswith(".example")


def test_repeat_demo_changes_nothing(demo):
    """Refuse a second load without modifying the file."""
    _, _, database = demo
    before = database.read_bytes()
    command(
        database.parent,
        "demo",
        password=secrets.token_urlsafe(),
        error="WardBook already has customers",
    )
    assert database.read_bytes() == before


def test_one_existing_customer_blocks_demo(cairo, session):
    """A single customer without staff or tickets blocks the load."""
    session.commit()
    with pytest.raises(ValueError, match="^WardBook already has customers$"):
        load_demo(session, secrets.token_urlsafe())
    session.commit()
    assert session.scalars(select(Account)).all() == [cairo]
    for model in (Asset, Case, Staff):
        assert session.scalar(select(model)) is None


@pytest.mark.parametrize("username", ["manager", "erp3", "other"])
def test_existing_staff_blocks_demo(session, username):
    """Catching a failed load and committing must preserve only the original user."""
    session.add(
        Staff(
            username=username,
            password_hash=PasswordHasher().hash(secrets.token_urlsafe()),
        )
    )
    session.commit()
    original = session.get(Staff, username).password_hash
    with pytest.raises(ValueError, match="^WardBook already has staff accounts$"):
        load_demo(session, secrets.token_urlsafe())
    session.commit()
    assert session.scalars(select(Staff.username)).all() == [username]
    assert session.get(Staff, username).password_hash == original
    for model in (Account, Asset, Case):
        assert session.scalar(select(model)) is None


def test_demo_rolls_back_on_missing_country(session):
    """Fail partway through the profiles and leave no demo records."""
    session.delete(session.get(Country, "France"))
    session.commit()
    with pytest.raises(RecordError, match="country"):
        load_demo(session, secrets.token_urlsafe())
    session.commit()
    for model in (Account, Asset, Case, Staff):
        assert session.scalar(select(model)) is None


def test_add_staff_command(tmp_path):
    """The new account signs in to the requested team."""
    password = secrets.token_urlsafe()
    command(tmp_path, "add-staff", "sam", "RIS", "3", password=password)
    with open_database(tmp_path / "wardbook.db")() as session:
        staff = check_password(session, "sam", password)
        assert (staff.username, staff.product, staff.zone) == ("sam", "RIS", "Zone 3")


def test_duplicate_username(tmp_path):
    """A second command cannot replace a manager."""
    password = secrets.token_urlsafe()
    command(tmp_path, "add-staff", "sam", "all", password=password)
    command(
        tmp_path,
        "add-staff",
        "sam",
        "RIS",
        "3",
        password=secrets.token_urlsafe(),
        error="That username is already taken.",
    )
    with open_database(tmp_path / "wardbook.db")() as session:
        staff = check_password(session, "sam", password)
        assert (staff.product, staff.zone) == (None, None)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("add-staff", "sam", "LIS", "3"), "Choose PACS, RIS or ERP."),
        (("add-staff", "sam", "RIS", "4"), "Choose zone 1, 2 or 3."),
        (("add-staff", " ", "all"), "Enter a username."),
        (("new-token", "other"), "Choose agents or live-chat."),
    ],
)
def test_command_errors(tmp_path, args, message):
    """Give one actionable message without repeating invalid input."""
    command(tmp_path, *args, password=secrets.token_urlsafe(), error=message)


@pytest.mark.parametrize("args", [("demo",), ("add-staff", "sam", "all")])
def test_empty_password(tmp_path, args):
    """Both password prompts refuse empty input."""
    command(tmp_path, *args, password="", error="Enter a password.")


def test_password_checks(demo):
    """Only the right username and password return the account."""
    sessions, password, _ = demo
    with sessions() as session:
        assert check_password(session, "ris3", password).username == "ris3"
        assert check_password(session, "ris3", secrets.token_urlsafe()) is None
        assert check_password(session, "missing", password) is None


def test_token_command(tmp_path):
    """Accept only the single token printed by the command."""
    token = command(tmp_path, "new-token", "live-chat")
    assert len(token) >= 43 and len(token.split()) == 1
    with open_database(tmp_path / "wardbook.db")() as session:
        assert check_token(session, token) == "live-chat"
        assert check_token(session, secrets.token_urlsafe()) is None


def test_token_command_replaces_previous_token(tmp_path):
    """A second invocation persists only the replacement for the app."""
    old = command(tmp_path, "new-token", "agents")
    new = command(tmp_path, "new-token", "agents")
    with open_database(tmp_path / "wardbook.db")() as session:
        assert check_token(session, old) is None
        assert check_token(session, new) == "agents"


def test_token_rotation(sessions):
    """Readers see the old token until commit and only its replacement after."""
    with sessions.begin() as writer:
        old = new_token(writer, "agents")
        other = new_token(writer, "live-chat")
    with sessions() as reader:
        with sessions.begin() as writer:
            new = new_token(writer, "agents")
            assert check_token(reader, old) == "agents"
            assert check_token(reader, new) is None
        assert check_token(reader, old) is None
        assert check_token(reader, new) == "agents"
        assert check_token(reader, other) == "live-chat"


def test_only_hashes_in_database(tmp_path):
    """Check on-disk bytes and both stored hash formats."""
    password = secrets.token_urlsafe()
    command(tmp_path, "add-staff", "sam", "all", password=password)
    token = command(tmp_path, "new-token", "agents")
    database = tmp_path / "wardbook.db"
    data = database.read_bytes()
    assert all(value.encode() not in data for value in (password, token))
    with open_database(database)() as session:
        encoded = session.get(Staff, "sam").password_hash
        assert PasswordHasher().verify(encoded, password)
        assert not PasswordHasher().check_needs_rehash(encoded)
        assert (
            session.get(AppToken, "agents").token_hash
            == sha256(token.encode()).hexdigest()
        )


def test_upgrade_populated_database(tmp_path):
    """Two startup writers preserve all old rows and add one nullable column."""
    path = tmp_path / "old.db"

    def snapshot(connection):
        """Compare every pre-upgrade value in insertion order."""
        return [
            connection.exec_driver_sql(f'SELECT * FROM "{table}" ORDER BY rowid').all()
            for table in ("Account", "Asset", "Case", "Country", "Staff", "AppToken")
        ]

    with open_database(path).begin() as db:
        load_demo(db, secrets.token_urlsafe())
        new_token(db, "agents")
        db.flush()
        connection = db.connection()
        columns = inspect(connection).get_columns("Account")
        if any(c["name"] == "ConcurrentUsers__c" for c in columns):
            connection.exec_driver_sql(
                "ALTER TABLE Account DROP COLUMN ConcurrentUsers__c"
            )
        accounts, *others = snapshot(connection)
        assert len(accounts) == 7 and all(others)

    ready = Barrier(2)

    def reopen(_):
        """Inspect the file after each independent startup."""
        ready.wait()
        with open_database(path)() as db:
            columns = inspect(db.connection()).get_columns("Account")
            column = next(c for c in columns if c["name"] == "ConcurrentUsers__c")
            assert column["nullable"] and column["type"].python_type is int
            return snapshot(db.connection())

    with ThreadPoolExecutor(2) as pool:
        for rows in pool.map(reopen, range(2)):
            assert rows[0] == [(*account, None) for account in accounts]
            assert rows[1:] == others
