"""Setup failures, file permissions and outside input."""

import os
import secrets
import subprocess
import sys
import termios
from concurrent.futures import ThreadPoolExecutor
from select import select as wait_for_input
from stat import S_IMODE

import pytest
from argon2 import PasswordHasher
from sqlalchemy import select

from wardbook.access import add_staff, check_password, check_token, new_token
from wardbook.models import Account, Country, Staff, open_database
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


def test_hidden_terminal_password(tmp_path):
    """A real terminal disables echo at the prompt and restores it after login setup."""
    password = secrets.token_urlsafe()
    master, slave = os.openpty()
    with (
        os.fdopen(master, "rb", buffering=0),
        os.fdopen(slave, "rb", buffering=0),
        subprocess.Popen(
            ["wardbook", "add-staff", "sam", "all"],
            env=dict(os.environ, WARDBOOK_DATA=str(tmp_path)),
            stdin=slave,
            stderr=slave,
            stdout=subprocess.PIPE,
            start_new_session=True,
        ) as process,
    ):
        try:
            assert wait_for_input([master], [], [], 10)[0]
            assert os.read(master, 256) == b"Password: "
            assert not termios.tcgetattr(slave)[3] & termios.ECHO
            os.write(master, password.encode() + b"\n")
            assert process.wait(timeout=10) == 0
            assert termios.tcgetattr(slave)[3] & termios.ECHO
        finally:
            if process.poll() is None:
                process.kill()
    with open_database(tmp_path / "wardbook.db")() as session:
        assert check_password(session, "sam", password) is not None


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


def test_demo_command_refuses_existing_staff(tmp_path):
    """Preserve an unrelated staff login and explain the refusal."""
    password = secrets.token_urlsafe().encode()
    created = run_cli(tmp_path, "add-staff", "sam", "all", data=password)
    assert created.returncode == 0
    database = tmp_path / "wardbook.db"
    before = database.read_bytes()
    result = run_cli(tmp_path, "demo", data=secrets.token_urlsafe().encode())
    assert result.returncode != 0
    assert result.stderr == b"WardBook already has staff accounts\n"
    assert database.read_bytes() == before


@pytest.mark.parametrize("args", [("demo",), ("add-staff", "sam", "all")])
def test_multiline_input_saves_nothing(tmp_path, args):
    """Never create accounts using just the first line of a password."""
    data = secrets.token_urlsafe().encode() + b"\r\n" + secrets.token_urlsafe().encode()
    result = run_cli(tmp_path, *args, data=data)
    assert result.returncode != 0
    assert result.stderr == b"Enter the password as one line of valid text.\n"
    with open_database(tmp_path / "wardbook.db")() as session:
        assert session.scalar(select(Staff)) is None
        assert session.scalar(select(Account)) is None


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


def test_rotation_after_closed_pipe(tmp_path):
    """A failed display happens after revocation and a retry restores access."""
    old = run_cli(tmp_path, "new-token", "agents")
    assert old.returncode == 0
    read, write = os.pipe()
    os.close(read)
    with os.fdopen(write, "wb") as output:
        failed = run_cli(tmp_path, "new-token", "agents", stdout=output)
    assert failed.returncode != 0
    sessions = open_database(tmp_path / "wardbook.db")
    with sessions() as session:
        assert check_token(session, old.stdout.decode().strip()) is None
    retry = run_cli(tmp_path, "new-token", "agents")
    assert retry.returncode == 0
    with sessions() as session:
        assert check_token(session, retry.stdout.decode().strip()) == "agents"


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


@pytest.mark.parametrize("location", ["shared", "first/second/shared"])
def test_simultaneous_commands(tmp_path, location):
    """Both apps can initialize the same empty location."""
    folder = tmp_path / location
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(run_cli, folder, "new-token", app)
            for app in ("agents", "live-chat")
        ]
    assert all(call.result().returncode == 0 for call in calls)
    with open_database(folder / "wardbook.db")() as session:
        for app, call in zip(("agents", "live-chat"), calls, strict=True):
            assert check_token(session, call.result().stdout.decode().strip()) == app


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


@pytest.mark.parametrize("existing", [False, True])
def test_world_writable_folder(tmp_path, existing):
    """Reject public write access before creating or changing storage."""
    database = tmp_path / "wardbook.db"
    if existing:
        database.touch()
        database.chmod(0o644)
    tmp_path.chmod(0o777)
    result = run_cli(tmp_path, "new-token", "agents")
    if existing:
        assert S_IMODE(database.stat().st_mode) == 0o644
        assert database.read_bytes() == b""
    else:
        assert not list(tmp_path.iterdir())
    assert result.returncode != 0
    assert result.stderr == b"Choose a private folder for WardBook data.\n"
    assert not result.stdout


@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_storage_link(tmp_path, suffix):
    """Reject database and side file links without touching their target."""
    target = tmp_path / "other"
    target.touch()
    target.chmod(0o644)
    link = tmp_path / f"wardbook.db{suffix}"
    link.symlink_to(target)
    result = run_cli(tmp_path, "new-token", "agents")
    assert S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_bytes() == b""
    assert link.is_symlink()
    assert result.returncode != 0
    assert result.stderr == b"Choose a private folder without database file links.\n"
    assert not result.stdout
    if suffix:
        assert not (tmp_path / "wardbook.db").exists()


def test_dangling_database_link(tmp_path):
    """Reject a link even if its destination does not yet exist."""
    target = tmp_path / "missing"
    link = tmp_path / "wardbook.db"
    link.symlink_to(target)
    result = run_cli(tmp_path, "new-token", "agents")
    assert result.returncode != 0
    assert result.stderr == b"Choose a private folder without database file links.\n"
    assert link.is_symlink()
    assert not target.exists()


@pytest.mark.parametrize("alias", ["alias", "chain"])
def test_link_before_parent_uses_one_private_database(tmp_path, alias):
    """Follow directory links before interpreting the parent component."""
    (tmp_path / "real" / "child").mkdir(parents=True)
    (tmp_path / "alias").symlink_to("real/child")
    (tmp_path / "chain").symlink_to("alias")
    (tmp_path / "storage").mkdir()
    result = run_cli(f"{alias}/../storage", "new-token", "agents", cwd=tmp_path)
    assert result.returncode == 0
    database = tmp_path / "real" / "storage" / "wardbook.db"
    assert database.stat().st_size > 0
    assert S_IMODE(database.stat().st_mode) == 0o600
    assert not (tmp_path / "storage" / "wardbook.db").exists()
    with open_database(database)() as session:
        assert check_token(session, result.stdout.decode().strip()) == "agents"


def test_link_to_world_writable_folder(tmp_path):
    """Check the target folder's permissions before creating the database."""
    target = tmp_path / "public"
    target.mkdir()
    target.chmod(0o777)
    link = tmp_path / "data"
    link.symlink_to(target, target_is_directory=True)
    result = run_cli(link, "new-token", "agents")
    assert result.returncode != 0
    assert result.stderr == b"Choose a private folder for WardBook data.\n"
    assert not list(target.iterdir())


def test_private_parent_folders(tmp_path):
    """Protect every new level and preserve the existing group-writable parent."""
    tmp_path.chmod(0o775)
    first = tmp_path / "first"
    second = first / "second"
    folder = second / "third"
    assert run_cli(folder, "new-token", "agents").returncode == 0
    assert S_IMODE(tmp_path.stat().st_mode) == 0o775
    assert [S_IMODE(p.stat().st_mode) for p in (first, second, folder)] == [0o700] * 3


@pytest.mark.parametrize("suffix", ["\u2028", "\x85", "\f"])
def test_pipe_preserves_separator(tmp_path, suffix):
    """Preserve non-CR/LF characters at the end of a password."""
    password = secrets.token_urlsafe() + suffix
    result = run_cli(tmp_path, "add-staff", "sam", "all", data=password.encode())
    assert result.returncode == 0
    with open_database(tmp_path / "wardbook.db")() as session:
        assert check_password(session, "sam", password) is not None


def test_pipe_crlf_ends_password(tmp_path):
    """Strip the CRLF terminator while preserving trailing password whitespace."""
    password = secrets.token_urlsafe() + " "
    data = password.encode() + b"\r\n"
    result = run_cli(tmp_path, "add-staff", "sam", "all", data=data)
    assert result.returncode == 0
    with open_database(tmp_path / "wardbook.db")() as session:
        assert check_password(session, "sam", password) is not None


def test_pipe_rejects_lone_cr(tmp_path):
    """A lone carriage return must not disappear from a password."""
    data = secrets.token_urlsafe().encode() + b"\r"
    result = run_cli(tmp_path, "add-staff", "sam", "all", data=data)
    assert result.returncode != 0
    assert result.stderr == b"Enter the password as one line of valid text.\n"


@pytest.mark.parametrize("username", ["sam", "unknown", "\udcff"])
def test_invalid_credentials_verify_once(session, username):
    """Count real Argon2 calls without recording credentials or measuring time."""
    password = secrets.token_urlsafe()
    add_staff(session, "sam", password)
    if username != "\udcff":
        password = "\ud800"
    calls = 0

    def count(frame, event, arg):
        """Count only entries into the real verification function."""
        nonlocal calls
        if event == "call" and frame.f_code is PasswordHasher.verify.__code__:
            calls += 1

    previous = sys.getprofile()
    try:
        sys.setprofile(count)
        assert check_password(session, username, password) is None
    finally:
        sys.setprofile(previous)
    assert calls == 1
