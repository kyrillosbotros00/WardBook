"""Setup failures, file permissions and outside input."""

import os
import secrets
import subprocess
from concurrent.futures import ThreadPoolExecutor
from stat import S_IMODE

import pytest
from sqlalchemy import select

from wardbook.access import add_staff, check_password, check_token, new_token
from wardbook.models import Country, Staff, open_database
from wardbook.setup import load_demo


def run_cli(folder, *args, data=b"", cwd=None, stdout=subprocess.PIPE):
    """Capture output privately and control the process creation mask."""
    return subprocess.run(
        ["wardbook", *args],
        input=data,
        stdout=stdout,
        stderr=subprocess.PIPE,
        env=dict(os.environ, WARDBOOK_DATA=str(folder)),
        cwd=cwd,
        umask=0o002,
        check=False,
    )


def test_private_storage(tmp_path):
    """Create owner-only storage even under a permissive mask."""
    folder = tmp_path / "private"
    result = run_cli(folder, "new-token", "agents")
    assert result.returncode == 0
    assert [
        S_IMODE(path.stat().st_mode) for path in (folder, folder / "wardbook.db")
    ] == [0o700, 0o600]


def test_private_journal(tmp_path):
    """Tighten a pre-existing file and its live journal without changing the parent."""
    database = tmp_path / "wardbook.db"
    tmp_path.chmod(0o775)
    database.touch()
    database.chmod(0o644)
    with open_database(database)() as session:
        new_token(session, "agents")
        journal = tmp_path / "wardbook.db-journal"
        assert [S_IMODE(p.stat().st_mode) for p in (tmp_path, database, journal)] == [
            0o775,
            0o600,
            0o600,
        ]


def test_existing_side_files(tmp_path):
    """Tighten existing SQLite side files before use."""
    database = tmp_path / "wardbook.db"
    sides = [tmp_path / f"wardbook.db-{suffix}" for suffix in ("wal", "shm", "journal")]
    for path in sides:
        path.touch()
        path.chmod(0o644)
    with sides[0].open() as wal, sides[1].open() as shm, sides[2].open() as journal:
        open_database(database)
        assert all(
            S_IMODE(os.fstat(f.fileno()).st_mode) == 0o600 for f in (wal, shm, journal)
        )


@pytest.mark.parametrize("folder", ["سجل ?#%20", ""])
def test_storage_location(tmp_path, folder):
    """Pass paths literally and treat empty settings as unset."""
    result = run_cli(folder, "new-token", "agents", cwd=tmp_path)
    assert result.returncode == 0
    assert (tmp_path / (folder or "data") / "wardbook.db").is_file()


def test_demo_keeps_app_token(session):
    """A token alone permits demo loading."""
    token = new_token(session, "agents")
    session.commit()
    load_demo(session, secrets.token_urlsafe())
    session.commit()
    assert session.get(Staff, "manager")
    assert check_token(session, token) == "agents"


@pytest.mark.parametrize("suffix", [b"\nextra", b"\n\n", b"\xff"])
def test_invalid_pipe(tmp_path, suffix):
    """Reject extra lines and invalid UTF-8 without echoing input."""
    data = secrets.token_urlsafe().encode() + suffix
    result = run_cli(tmp_path, "add-staff", "sam", "all", data=data)
    assert result.returncode != 0
    assert result.stderr == b"Enter the password as one line of valid text.\n"
    assert not result.stdout


def test_closed_pipe(tmp_path):
    """Give recovery instructions after committed output cannot be delivered."""
    read, write = os.pipe()
    os.close(read)
    with os.fdopen(write, "wb") as output:
        result = run_cli(tmp_path, "new-token", "agents", stdout=output)
    assert result.returncode != 0
    assert (
        result.stderr
        == b"Run new-token again because the token could not be displayed.\n"
    )


@pytest.mark.parametrize(
    "args",
    [
        ("unknown",),
        ("new-token", "other"),
        ("add-staff", "sam", "BAD", "1"),
        ("add-staff", "sam", "RIS", "4"),
    ],
)
def test_bad_arguments(tmp_path, args):
    """Refuse bad arguments without reading even malformed input or creating storage."""
    folder = tmp_path / "unused"
    result = run_cli(folder, *args, data=b"\xff")
    assert result.returncode != 0
    assert b"password" not in result.stderr
    assert not folder.exists()


def test_concurrent_initialization(tmp_path):
    """Serialize first-time table creation and country loading."""
    database = tmp_path / "wardbook.db"
    with ThreadPoolExecutor(6) as pool:
        factories = list(pool.map(open_database, [database] * 6))
    for sessions in factories:
        with sessions() as session:
            assert len(session.scalars(select(Country)).all()) == 249


def test_simultaneous_commands(tmp_path):
    """Both apps can initialize the same empty location."""
    folder = tmp_path / "shared"
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(run_cli, folder, "new-token", app)
            for app in ("agents", "live-chat")
        ]
    assert all(call.result().returncode == 0 for call in calls)


@pytest.mark.parametrize("field", ["username", "password"])
def test_invalid_staff_text(session, field):
    """Report malformed account input without leaking its contents."""
    values = {"username": "sam", "password": secrets.token_urlsafe()}
    values[field] = "\ud800"
    with pytest.raises(
        ValueError, match="^Enter valid text for the username and password.$"
    ):
        add_staff(session, **values)


@pytest.mark.parametrize("field", ["username", "password"])
def test_invalid_login_text(session, field):
    """Treat malformed credentials as invalid."""
    values = {"username": "sam", "password": secrets.token_urlsafe()}
    values[field] = "\ud800"
    assert check_password(session, **values) is None


def test_invalid_token_text(session):
    """Treat malformed bearer text as invalid."""
    assert check_token(session, "\ud800") is None
