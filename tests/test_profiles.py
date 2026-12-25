"""Customer profile rules against a fresh SQLite file per test."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from wardbook.models import Account, Asset, open_database
from wardbook.records import (
    RecordError,
    _save,
    add_asset,
    change_version,
    remove_asset,
    save_account,
)


def test_cairo_zone(cairo):
    """Egypt belongs to Zone 2."""
    assert cairo.Zone__c == "Zone 2"


def test_new_profile_normalizes_display_names(session, fields):
    """Store single spaces in both names on first save."""
    account = save_account(
        session, dict(fields, Name=" Nile  Crest Hospital ", Site=" Cairo  Main ")
    )
    session.refresh(account)
    assert (account.Name, account.Site) == ("Nile Crest Hospital", "Cairo Main")


def test_profile_edit_keeps_new_product(session, cairo, fields):
    """An edit before commit keeps the product installed on the same branch."""
    product_id = add_asset(session, cairo, "PACS", "5.0").Id
    saved = save_account(session, dict(fields, Site="Dubai"), cairo)
    assert [asset.Id for asset in saved.assets] == [product_id]
    session.commit()
    assert [asset.Id for asset in saved.assets] == [product_id]


def test_unchanged_save_returns_concurrent_edits(tmp_path, fields):
    """Submitting an unchanged profile returns the other session's corrections."""
    sessions = open_database(tmp_path / "unchanged.db")
    with sessions.begin() as session:
        account_id = save_account(session, fields).Id

    with sessions() as first, sessions() as second:
        stale = second.get(Account, account_id)
        updated = dict(
            fields,
            Name="École St. John's",
            Site="Dubai",
            BillingCountry="United Arab Emirates",
            ContractEndDate__c=fields["ContractEndDate__c"] - timedelta(days=1),
        )
        save_account(first, updated, first.get(Account, account_id))
        first.commit()

        returned = save_account(second, fields, stale)
        assert returned.Id == account_id
        assert {key: getattr(returned, key) for key in fields} == updated


@pytest.mark.parametrize(("days", "active"), [(-1, False), (0, True), (1, True)])
def test_contract_includes_last_utc_day(session, fields, days, active):
    """A contract expires the day after its end date."""
    fields["ContractEndDate__c"] += timedelta(days=days)
    assert save_account(session, fields).ContractActive__c is active


@pytest.mark.parametrize(
    "field", ["Name", "Site", "BillingCountry", "ContractEndDate__c"]
)
@pytest.mark.parametrize("missing", [None, "   "])
def test_required_profile_field(session, fields, field, missing):
    """Name the omitted or blank field."""
    if missing is None:
        del fields[field]
    else:
        fields[field] = missing
    with pytest.raises(RecordError) as error:
        save_account(session, fields)
    assert error.value.code == "REQUIRED_FIELD_MISSING"
    assert error.value.fields == [field]
    assert error.value.message


def test_unknown_country(session, fields):
    """Only countries in the list can be saved."""
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, BillingCountry="Atlantis"))
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["BillingCountry"]


def test_duplicate_ignores_spaces_and_case(session, cairo, fields):
    """Reject a second spelling of the same branch."""
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, Name="nile  crest HOSPITAL ", Site=" cairo"))
    assert error.value.code == "DUPLICATE_VALUE"
    assert error.value.fields == ["Name", "Site"]
    assert session.scalars(select(Account)).all() == [cairo]


def test_duplicate_accented_name(session, fields):
    """Keep accents and apostrophes while comparing without case."""
    fields["Name"] = "École St. John's"
    assert save_account(session, fields).Name == fields["Name"]
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, Name="ÉCOLE ST. JOHN'S"))
    assert error.value.code == "DUPLICATE_VALUE"


def test_accented_initial_ignores_case(session, fields):
    """Changing only the accented letter's case still identifies the branch."""
    save_account(session, dict(fields, Name="École St. John's"))
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, Name="école St. John's"))
    assert error.value.code == "DUPLICATE_VALUE"


def test_duplicate_in_another_country(session, cairo, fields):
    """Country is not part of the branch identity."""
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, BillingCountry="United Arab Emirates"))
    assert error.value.code == "DUPLICATE_VALUE"


@pytest.mark.parametrize("name_first", [True, False])
def test_two_sessions_keep_branch_unique(tmp_path, fields, name_first):
    """Edits to different fields must leave the stored branch unique."""
    sessions = open_database(tmp_path / "edits.db")
    with sessions.begin() as session:
        account_id = save_account(session, fields).Id

    with sessions() as first, sessions() as second:
        original = first.get(Account, account_id)
        stale = second.get(Account, account_id)
        rename = dict(fields, Name="École St. John's")
        move = dict(fields, Site="Dubai")
        save_account(first, rename if name_first else move, original)
        first.commit()
        save_account(second, move if name_first else rename, stale)
        second.commit()

    with sessions() as session:
        stored = session.get(Account, account_id)
        assert (stored.Name, stored.Site) == ("École St. John's", "Dubai")
        duplicate = dict(fields, Name=stored.Name, Site=stored.Site)
        with pytest.raises(RecordError) as error:
            save_account(session, duplicate)
        assert error.value.code == "DUPLICATE_VALUE"


@pytest.mark.parametrize("field", ["BillingCountry", "ContractEndDate__c"])
def test_saved_profile_matches_database_before_commit(tmp_path, fields, field):
    """Return the saved zone and contract status after another session edits them."""
    sessions = open_database(tmp_path / "returned.db")
    with sessions.begin() as session:
        account_id = save_account(session, fields).Id

    changes = {
        "BillingCountry": "United Arab Emirates",
        "ContractEndDate__c": fields["ContractEndDate__c"] - timedelta(days=1),
    }
    with sessions() as first, sessions() as second:
        original = first.get(Account, account_id)
        stale = second.get(Account, account_id)
        save_account(first, fields | {field: changes[field]}, original)
        first.commit()

        saved = save_account(second, dict(fields, Site="Dubai"), stale)
        returned = (saved.Zone__c, saved.ContractActive__c)
        second.refresh(saved)
        assert getattr(saved, field) == changes[field]
        assert returned == (saved.Zone__c, saved.ContractActive__c)


def test_another_branch(session, cairo, fields):
    """The same customer can have the same product in Dubai."""
    dubai = save_account(
        session, dict(fields, Site="Dubai", BillingCountry="United Arab Emirates")
    )
    assert dubai.Id != cairo.Id
    add_asset(session, cairo, "PACS", "5.0")
    assert add_asset(session, dubai, "PACS", "4.2").AccountId == dubai.Id


def test_duplicate_product(session, cairo):
    """A refused second product leaves the original version intact."""
    original = add_asset(session, cairo, "PACS", "5.0")
    assert cairo.assets == [original]
    with pytest.raises(RecordError) as error:
        add_asset(session, cairo, "PACS", "4.2")
    assert error.value.code == "DUPLICATE_VALUE"
    assert error.value.fields == ["Product__c"]
    assert cairo.assets == [original]
    assert session.scalars(select(Asset)).all() == [original]
    assert original.Version__c == "5.0"


def test_unknown_product(session, cairo):
    """Reject products outside the supported list."""
    with pytest.raises(RecordError) as error:
        add_asset(session, cairo, "LIS", "5.0")
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["Product__c"]
    assert cairo.assets == []


@pytest.mark.parametrize("version", ["5.0", " 5.0.3 ", "5.0.3.1123", "", "  ", None])
def test_saved_version(session, cairo, version):
    """Trim spaces and store unknown versions as null."""
    asset = add_asset(session, cairo, "RIS", version)
    session.expire_all()
    assert asset.Version__c == ((version or "").strip() or None)


@pytest.mark.parametrize("version", ["5", "v5.0", "5.0.", "5.0.3.1.2", "٥.٠"])
def test_invalid_version(session, cairo, version):
    """Explain the version format without adding an asset."""
    with pytest.raises(RecordError) as error:
        add_asset(session, cairo, "PACS", version)
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["Version__c"]
    assert error.value.message == "A version looks like 5.0 or 5.0.3.1123"
    assert cairo.assets == []


def test_profile_edit_recomputes_fields(session, cairo, fields):
    """Correct the profile without replacing it or storing derived values."""
    columns = {c["name"] for c in inspect(session.connection()).get_columns("Account")}
    assert columns.isdisjoint({"Zone__c", "ContractActive__c"})
    assert cairo.Zone__c == "Zone 2" and cairo.ContractActive__c
    fields.update(
        Name="  مستشفى   النيل ", Site=" دبي ", BillingCountry="United Arab Emirates"
    )
    fields["ContractEndDate__c"] -= timedelta(days=1)
    assert save_account(session, fields, cairo) is cairo
    assert cairo.Zone__c == "Zone 3" and not cairo.ContractActive__c
    session.expire_all()
    assert (cairo.Name, cairo.Site) == ("مستشفى النيل", "دبي")


@pytest.mark.parametrize("country", ["Atlantis", "Egypt"])
def test_refused_edit_preserves_profile(session, cairo, fields, country):
    """Recover from validation and database failures within the same transaction."""
    dubai = save_account(
        session, dict(fields, Site="Dubai", BillingCountry="United Arab Emirates")
    )
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, BillingCountry=country), dubai)
    assert error.value.code == (
        "INVALID_FIELD" if country == "Atlantis" else "DUPLICATE_VALUE"
    )
    assert (dubai.Site, dubai.BillingCountry) == ("Dubai", "United Arab Emirates")
    add_asset(session, dubai, "ERP", "")
    session.commit()
    assert session.get(Account, cairo.Id) is cairo
    assert (dubai.Site, dubai.BillingCountry) == ("Dubai", "United Arab Emirates")


@pytest.mark.parametrize("version", ["5", "v5.0", "5.0.", "5.0.3.1.2", "٥.٠"])
def test_refused_version_change(session, cairo, version):
    """Keep the old version and allow the next correction."""
    asset = add_asset(session, cairo, "ERP", "5.0")
    with pytest.raises(RecordError) as error:
        change_version(session, asset, version)
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["Version__c"]
    assert error.value.message == "A version looks like 5.0 or 5.0.3.1123"
    assert asset.Version__c == "5.0"
    session.expire_all()
    assert asset.Version__c == "5.0"
    assert change_version(session, asset, " 5.1 ") is asset
    session.expire_all()
    assert asset.Version__c == "5.1"


@pytest.mark.parametrize("version", ["5.0", " 5.0.3 ", "5.0.3.1123", ""])
def test_changed_version(session, cairo, version):
    """Persist every supported version format when editing an installation."""
    asset = add_asset(session, cairo, "ERP", "4.2")
    change_version(session, asset, version)
    session.expire_all()
    assert asset.Version__c == (version.strip() or None)


def test_remove_asset(session, cairo):
    """Remove one product from both the collection and the database."""
    asset = add_asset(session, cairo, "PACS", "")
    other = add_asset(session, cairo, "RIS", "")
    remove_asset(session, asset)
    assert cairo.assets == [other]
    assert session.get(Asset, asset.Id) is None


@pytest.fixture
def saved_asset(tmp_path, fields):
    """Commit one product and return its ID with the session factory."""
    sessions = open_database(tmp_path / "assets.db")
    with sessions.begin() as session:
        account = save_account(session, fields)
        asset_id = add_asset(session, account, "PACS", "5.0").Id
    return sessions, asset_id


def test_remove_asset_in_fresh_session(saved_asset):
    """Remove a product loaded without its account."""
    sessions, asset_id = saved_asset
    with sessions.begin() as session:
        remove_asset(session, session.get(Asset, asset_id))
    with sessions() as session:
        assert session.get(Asset, asset_id) is None


def test_change_version_in_fresh_session(saved_asset):
    """Update a product loaded without its account."""
    sessions, asset_id = saved_asset
    with sessions.begin() as session:
        change_version(session, session.get(Asset, asset_id), "5.1")
    with sessions() as session:
        assert session.get(Asset, asset_id).Version__c == "5.1"


@pytest.mark.parametrize("model", [Account, Asset])
def test_database_rejects_duplicate(session, cairo, model):
    """Bypass the save functions to prove SQLite enforces uniqueness."""
    row = cairo if model is Account else add_asset(session, cairo, "PACS", "")
    assert re.fullmatch("[a-zA-Z0-9]{18}", row.Id)
    assert row.CreatedDate.date() == datetime.now(UTC).date()
    values = {c.key: getattr(row, c.key) for c in inspect(model).column_attrs}
    values.pop("Id")
    with (
        pytest.raises(IntegrityError, match="UNIQUE constraint failed"),
        session.begin_nested(),
    ):
        session.add(model(**values))


def test_caller_can_roll_back(session, cairo):
    """Saving a profile leaves the final commit to the caller."""
    session.rollback()
    assert session.scalar(select(Account)) is None


@pytest.mark.parametrize("model", [Account, Asset])
def test_simultaneous_saves(tmp_path, fields, model):
    """Two writers get one saved row and one usable session after refusal."""
    sessions = open_database(tmp_path / "race.db")
    if model is Asset:
        with sessions.begin() as session:
            save_account(session, fields)
    ready = Barrier(2)

    def save():
        with sessions.begin() as session:
            account = session.scalar(select(Account))
            ready.wait(timeout=3)
            try:
                if model is Account:
                    save_account(session, fields)
                else:
                    add_asset(session, account, "PACS", "")
            except RecordError as error:
                assert session.scalar(select(model)) is not None
                return error.code
            return "saved"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(save) for _ in range(2)]
    assert sorted(result.result() for result in results) == ["DUPLICATE_VALUE", "saved"]


@pytest.mark.parametrize("model", [Account, Asset])
def test_refused_save_releases_writer(tmp_path, fields, model):
    """A second connection can write while the refused session stays open."""
    sessions = open_database(tmp_path / "writers.db")
    with sessions.begin() as session:
        account = save_account(session, fields)
        add_asset(session, account, "PACS", "")
        account_id = account.Id

    with sessions() as first, sessions.begin() as second:
        with pytest.raises(RecordError) as error:
            if model is Account:
                save_account(first, fields)
            else:
                add_asset(first, first.get(Account, account_id), "PACS", "")
        assert error.value.code == "DUPLICATE_VALUE"
        second.connection().exec_driver_sql("PRAGMA busy_timeout=0")
        save_account(second, dict(fields, Site="Dubai"))
        assert first.get(Account, account_id).Site == "Cairo"


@pytest.mark.parametrize("value", ["invalid", "2026-12-24", 0, datetime.now(UTC)])
def test_invalid_contract_date_before_database_access(session, fields, value):
    """Reject non-date values before even looking up the country."""
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, ContractEndDate__c=value))
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["ContractEndDate__c"]
    assert error.value.message == "Enter a valid contract end date."
    assert not session.in_transaction()


def test_duplicate_preserves_pending_edit(session, cairo, fields):
    """Keep an earlier unflushed edit when a product save fails."""
    add_asset(session, cairo, "PACS", "")
    session.commit()
    tomorrow = fields["ContractEndDate__c"] + timedelta(days=1)
    cairo.ContractEndDate__c = tomorrow
    with pytest.raises(RecordError) as error:
        add_asset(session, cairo, "PACS", "")
    assert error.value.code == "DUPLICATE_VALUE"
    session.commit()
    assert cairo.ContractEndDate__c == tomorrow


@pytest.mark.parametrize("failure", [KeyboardInterrupt, RuntimeError])
def test_failed_save_releases_writer(saved_asset, failure):
    """Undo flushed work and let another connection write before the session closes."""
    sessions, asset_id = saved_asset
    interruption = failure()
    with sessions() as first, sessions.begin() as second:
        asset = first.get(Asset, asset_id)
        with pytest.raises(failure) as caught, _save(first, "", []):
            change_version(first, asset, "5.1")
            raise interruption
        assert caught.value is interruption
        assert asset.Version__c == "5.0"
        second.connection().exec_driver_sql("PRAGMA busy_timeout=0")
        change_version(second, second.get(Asset, asset_id), "5.2")


def test_interrupted_save_preserves_caller_transaction(saved_asset):
    """Keep the caller's first edit when a later edit is interrupted."""
    sessions, asset_id = saved_asset
    with sessions.begin() as session:
        asset = session.get(Asset, asset_id)
        change_version(session, asset, "5.1")
        with pytest.raises(KeyboardInterrupt), _save(session, "", []):
            change_version(session, asset, "5.2")
            raise KeyboardInterrupt
    with sessions() as session:
        assert session.get(Asset, asset_id).Version__c == "5.1"


@pytest.mark.parametrize(
    "value, expected",
    [
        (1, 1),
        (1000000, 1000000),
        (" 025 ", 25),
        ("0000025", 25),
        ("00000025", 25),
        pytest.param("0" * 5000 + "25", 25, id="padded"),
        (" ", None),
        (None, None),
    ],
)
def test_concurrent_users(session, fields, value, expected):
    """Read normalized form text and direct integer inputs back from SQLite."""
    account = save_account(session, dict(fields, ConcurrentUsers__c=value))
    session.refresh(account)
    assert account.ConcurrentUsers__c == expected


@pytest.mark.parametrize(
    "value",
    [
        0,
        -5,
        2.5,
        25.0,
        True,
        False,
        "many",
        "٢٥",
        1000001,
        "1,000",
        pytest.param("0" * 5000, id="zeros"),
        pytest.param("9" * 5000, id="long"),
    ],
)
def test_invalid_concurrent_users(session, fields, value):
    """Refuse invalid counts before writing any profile."""
    with pytest.raises(RecordError) as error:
        save_account(session, dict(fields, ConcurrentUsers__c=value))
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["ConcurrentUsers__c"]
    assert error.value.message == "Enter a whole number from 1 to 1,000,000."
    assert session.scalar(select(Account)) is None
