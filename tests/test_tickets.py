"""Ticket rules against independent SQLite files."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from wardbook.models import Case
from wardbook.records import (
    RecordError,
    add_asset,
    change_version,
    create_case,
    list_cases,
    save_account,
    update_case,
)


@pytest.fixture
def ticket(cairo):
    """Supply just the required agent fields."""
    return {"AccountId": cairo.Id, "Product__c": "PACS", "Subject": "Missing images"}


def check_error(error, code, field, message=None):
    """Check both the staff message and the agent response."""
    assert error.code == code
    assert error.fields == [field]
    if message is None:
        assert field in error.message
    else:
        assert error.message == message


def test_first_two_numbers_and_status(session, ticket):
    """Start at 1001 and open both tickets."""
    cases = [create_case(session, ticket) for _ in range(2)]
    assert [(c.CaseNumber, c.Status) for c in cases] == [
        ("00001001", "Open"),
        ("00001002", "Open"),
    ]
    assert cases[0].Id != cases[1].Id
    assert cases[0].CreatedDate.date() == datetime.now(UTC).date()


def test_agent_fields_round_trip(session, ticket):
    """Preserve the complete summary and Arabic conversation."""
    values = dict(
        ticket,
        SuppliedName="École St. John's",
        SuppliedEmail="demo@example.org",
        ProductVersion__c="5.0.3.1123",
        Description="  Missing images\n  after update  ",
        Transcript__c="  مرحبا\r\n  أين الصور؟  \n",
        Type="Question",
        OriginalType__c="Problem",
        EscalationReason__c="new_reason",
        EscalationKey__c="retry",
        Language__c="ar",
    )
    case = create_case(session, values)
    session.refresh(case)
    assert {key: getattr(case, key) for key in values} == values


@pytest.mark.parametrize(
    ("name", "site", "country", "product", "team"),
    [
        ("Nile Crest Hospital", "Cairo", "Egypt", "PACS", "PACS · Zone 2"),
        ("Nile Crest Hospital", "Dubai", "United Arab Emirates", "RIS", "RIS · Zone 3"),
        ("Cedarfall General", "Main", "United States", "ERP", "ERP · Zone 1"),
    ],
)
def test_team_for_branch(session, fields, name, site, country, product, team):
    """Derive the team without a stored team or zone."""
    account = save_account(
        session, dict(fields, Name=name, Site=site, BillingCountry=country)
    )
    case = create_case(
        session, {"AccountId": account.Id, "Product__c": product, "Subject": "Help"}
    )
    assert case.account is account
    assert case.team == team
    assert not any(
        "team" in c.key.lower() or "zone" in c.key.lower()
        for c in inspect(Case).columns
    )


def test_country_change_moves_ticket(session, cairo, fields, ticket):
    """Recompute the team and zone filter after correcting the branch."""
    case = create_case(session, ticket)
    assert case.team == "PACS · Zone 2"
    save_account(session, dict(fields, BillingCountry="Kuwait"), cairo)
    assert case.team == "PACS · Zone 3"
    assert list_cases(session, zone="Zone 2") == []
    assert list_cases(session, zone="Zone 3") == [case]


def test_upgrade_keeps_ticket_version(session, cairo, ticket):
    """Keep the version reported at creation."""
    asset = add_asset(session, cairo, "PACS", "5.0")
    case = create_case(session, dict(ticket, ProductVersion__c="5.0"))
    change_version(session, asset, "5.1")
    session.refresh(case)
    assert case.ProductVersion__c == "5.0"


def test_three_attempts_save_once(session, ticket):
    """Name the repeated key on both retries."""
    values = dict(ticket, EscalationKey__c="same")
    case = create_case(session, values)
    for _ in range(2):
        with pytest.raises(RecordError) as error:
            create_case(session, values)
        check_error(error.value, "DUPLICATE_VALUE", "EscalationKey__c")
    session.commit()
    assert list_cases(session) == [case]


def simultaneous_calls(sessions, requests):
    """Start twelve independent transactions together."""
    ready = Barrier(12)

    def send(values):
        """Return the saved number or the duplicate code."""
        with sessions.begin() as session:
            ready.wait(timeout=3)
            try:
                return create_case(session, values).CaseNumber
            except RecordError as error:
                check_error(error, "DUPLICATE_VALUE", "EscalationKey__c")
                return error.code

    with ThreadPoolExecutor(max_workers=12) as pool:
        calls = [pool.submit(send, values) for values in requests]
    return sorted(call.result() for call in calls)


def test_twelve_retries_save_once(sessions, session, ticket):
    """Allow only one call to claim the key."""
    session.commit()
    results = simultaneous_calls(sessions, [dict(ticket, EscalationKey__c="same")] * 12)
    assert results == ["00001001"] + ["DUPLICATE_VALUE"] * 11
    assert len(list_cases(session)) == 1


def test_concurrent_key_variants(sessions, session, ticket):
    """Only one spelling can claim a Unicode key across connections."""
    session.commit()
    requests = [dict(ticket, EscalationKey__c=key) for key in ("Straße", "STRASSE")]
    results = simultaneous_calls(sessions, requests * 6)
    assert results == ["00001001"] + ["DUPLICATE_VALUE"] * 11
    assert len(list_cases(session)) == 1


def test_database_rejects_key_variant(session, ticket):
    """Enforce Unicode uniqueness even for a direct insert."""
    create_case(session, dict(ticket, EscalationKey__c="École"))
    with (
        pytest.raises(IntegrityError, match="EscalationKey__c"),
        session.begin_nested(),
    ):
        session.add(Case(**ticket, CaseNumber="00001002", EscalationKey__c="éCOLE"))


def test_twelve_distinct_numbers(sessions, session, ticket):
    """Serialize number assignment even without keys."""
    session.commit()
    assert simultaneous_calls(sessions, [ticket] * 12) == [
        f"{n:08d}" for n in range(1001, 1013)
    ]
    assert len(list_cases(session)) == 12


@pytest.mark.parametrize("field", ["CaseNumber", "EscalationKey__c"])
def test_database_enforces_unique_fields(session, ticket, field):
    """Bypass the save function and collide on just one column."""
    case = create_case(session, dict(ticket, EscalationKey__c="same"))
    values = dict(
        ticket, CaseNumber="00001002", EscalationKey__c="other", Status="Open"
    )
    values[field] = getattr(case, field)
    with pytest.raises(IntegrityError, match=field), session.begin_nested():
        session.add(Case(**values))


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"EscalationKey__c": ""},
        {"EscalationKey__c": None},
        {"EscalationKey__c": "  "},
    ],
)
def test_without_key_saves_both(session, ticket, extra):
    """Treat absent and empty keys as unkeyed tickets."""
    for _ in range(2):
        create_case(session, ticket | extra)
    assert len(list_cases(session)) == 2


def test_uninstalled_product(session, ticket, cairo):
    """Keep a ticket even when the branch has no assets."""
    assert not cairo.assets
    assert create_case(session, ticket).Product__c == "PACS"


@pytest.mark.parametrize("field", ["AccountId", "Product__c", "Subject"])
@pytest.mark.parametrize("extra", [(), (None,), ("  ",)])
def test_required_ticket_field(session, ticket, field, extra):
    """Reject absent, null and blank required fields."""
    del ticket[field]
    if extra:
        ticket[field] = extra[0]
    session.commit()
    with pytest.raises(RecordError) as error:
        create_case(session, ticket)
    check_error(error.value, "REQUIRED_FIELD_MISSING", field)
    assert not session.in_transaction()


@pytest.mark.parametrize(
    "field", ["Id", "CaseNumber", "CreatedDate", "Status", "Resolution__c"]
)
def test_read_only_on_create(session, ticket, field):
    """Reject attempts to supply system or staff fields."""
    session.commit()
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: None})
    check_error(error.value, "INSUFFICIENT_ACCESS_OR_READONLY", field)
    assert not session.in_transaction()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("team", "PACS"),
        ("account", {}),
        ("Product__c", "LIS"),
        ("Type", "Other"),
        ("OriginalType__c", "Other"),
        ("ProductVersion__c", "v5.0"),
        ("AccountId", 42),
        ("Product__c", []),
        ("Subject", False),
        ("Transcript__c", {}),
        ("Description", []),
        ("Language__c", 1),
        ("SuppliedName", []),
        ("SuppliedEmail", True),
        ("EscalationKey__c", []),
        ("EscalationReason__c", 0),
        ("ProductVersion__c", 3),
        ("Type", 42),
        ("OriginalType__c", []),
    ],
)
def test_invalid_agent_field_before_database(session, ticket, field, value):
    """Validate names, choices and JSON types before looking up the account."""
    session.commit()
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: value})
    check_error(error.value, "INVALID_FIELD", field)
    assert not session.in_transaction()


def test_unknown_account(session, ticket):
    """Reject references to missing branches."""
    with pytest.raises(RecordError) as error:
        create_case(session, dict(ticket, AccountId="missing"))
    check_error(error.value, "INVALID_FIELD", "AccountId")


@pytest.mark.parametrize(
    ("status", "kind", "resolution", "field"),
    [
        ("Pending", None, None, "Status"),
        (None, None, None, "Status"),
        ("Open", "Other", None, "Type"),
        ("Open", [], None, "Type"),
        ("Open", None, 42, "Resolution__c"),
    ],
)
def test_invalid_staff_field(session, ticket, status, kind, resolution, field):
    """Reject bad staff edits before loading the stored ticket."""
    case = create_case(session, ticket)
    session.commit()
    with pytest.raises(RecordError) as error:
        update_case(session, case, status, kind, resolution)
    message = "Enter text for Resolution." if field == "Resolution__c" else None
    check_error(error.value, "INVALID_FIELD", field, message)
    assert not session.in_transaction()


@pytest.mark.parametrize("resolution", [None, "", " \n "])
def test_close_needs_resolution(session, ticket, resolution):
    """A failed close leaves all fields alone."""
    case = create_case(session, ticket)
    with pytest.raises(RecordError) as error:
        update_case(session, case, "Closed", "Problem", resolution)
    check_error(
        error.value,
        "REQUIRED_FIELD_MISSING",
        "Resolution__c",
        "Enter Resolution before closing the ticket.",
    )
    session.refresh(case)
    assert (case.Status, case.Type) == ("Open", None)


def test_reopen_keeps_resolution(session, ticket):
    """Reopening without new text keeps the solution."""
    case = create_case(session, ticket)
    update_case(session, case, "Closed", None, "Fixed")
    update_case(session, case, "Open", None, "")
    session.refresh(case)
    assert (case.Status, case.Resolution__c) == ("Open", "Fixed")


def test_type_change_keeps_original(session, ticket):
    """Default the agent classification from Type and preserve it."""
    case = create_case(session, dict(ticket, Type="Problem"))
    update_case(session, case, "Open", "Question", None)
    session.refresh(case)
    assert (case.Type, case.OriginalType__c) == ("Question", "Problem")


def test_filters_and_newest_first(session, ticket):
    """Combine filters and order the matching tickets newest first."""
    first = create_case(session, ticket)
    second = create_case(session, dict(ticket, Product__c="RIS"))
    update_case(session, second, "In progress", None, None)
    third = create_case(session, ticket)
    assert list_cases(session) == [third, second, first]
    assert list_cases(session, product="PACS") == [third, first]
    assert list_cases(session, status="Open") == [third, first]
    assert list_cases(session, "RIS", "Zone 2", "In progress") == [second]
    assert list_cases(session, "RIS", "Zone 2", "Open") == []


@pytest.fixture
def saved_case(session, ticket):
    """Commit an open ticket with a draft resolution."""
    case = create_case(session, dict(ticket, EscalationKey__c="same"))
    update_case(session, case, "Open", None, "Draft")
    case_id = case.Id
    session.commit()
    return case_id


@pytest.mark.parametrize("close_first", [True, False])
def test_concurrent_close_and_clear(sessions, saved_case, close_first):
    """Refuse whichever edit would leave a closed ticket without text."""
    close = ("Closed", None, "Draft")
    clear = ("Open", None, "")
    with sessions() as first, sessions() as second:
        stale = second.get(Case, saved_case)
        update_case(
            first, first.get(Case, saved_case), *(close if close_first else clear)
        )
        first.commit()
        with pytest.raises(RecordError) as error:
            update_case(second, stale, *(clear if close_first else close))
        check_error(
            error.value,
            "REQUIRED_FIELD_MISSING",
            "Resolution__c",
            "Enter Resolution before closing the ticket.",
        )
        second.commit()
    with sessions() as session:
        case = session.get(Case, saved_case)
        assert case.Status == ("Closed" if close_first else "Open")
        assert case.Resolution__c == ("Draft" if close_first else None)


def test_stale_edit_returns_saved_values(sessions, saved_case):
    """Keep another session's status and return the merged row."""
    with sessions() as first, sessions() as second:
        stale = second.get(Case, saved_case)
        update_case(first, first.get(Case, saved_case), "In progress", None, "New")
        first.commit()
        saved = update_case(second, stale, "Open", "Problem", "Draft")
        assert (saved.Status, saved.Type, saved.Resolution__c) == (
            "In progress",
            "Problem",
            "New",
        )
        second.refresh(saved)
        assert (saved.Status, saved.Type, saved.Resolution__c) == (
            "In progress",
            "Problem",
            "New",
        )


@pytest.mark.parametrize("failure", ["duplicate", "missing", "close"])
def test_failed_ticket_releases_writer(sessions, saved_case, ticket, failure):
    """Leave the refused session open while another connection writes."""
    with sessions() as first, sessions.begin() as second:
        with pytest.raises(RecordError):
            if failure == "duplicate":
                create_case(first, dict(ticket, EscalationKey__c="same"))
            elif failure == "missing":
                create_case(first, dict(ticket, AccountId="missing"))
            else:
                update_case(first, first.get(Case, saved_case), "Closed", None, "")
        second.connection().exec_driver_sql("PRAGMA busy_timeout=0")
        create_case(second, ticket)


def test_failed_saves_keep_earlier_edits(session, saved_case, ticket):
    """Keep pending changes through create and update failures."""
    case = session.get(Case, saved_case)
    case.Type = "Problem"
    with pytest.raises(RecordError):
        create_case(session, dict(ticket, EscalationKey__c="same"))
    case.Status = "In progress"
    with pytest.raises(RecordError):
        update_case(session, case, "Closed", None, "")
    session.commit()
    assert (case.Type, case.Status) == ("Problem", "In progress")


def test_caller_owns_commit(session, saved_case, ticket):
    """Rollback undoes both kinds of ticket save."""
    update_case(session, session.get(Case, saved_case), "Closed", None, "Fixed")
    create_case(session, ticket)
    session.rollback()
    assert session.scalars(select(Case.Status)).all() == ["Open"]


def test_loaded_team_tracks_another_session(sessions, saved_case, fields):
    """An already displayed ticket follows a branch correction on the next read."""
    with sessions() as reader, sessions.begin() as writer:
        case = reader.get(Case, saved_case)
        assert case.team == "PACS · Zone 2"
        branch = writer.get(Case, saved_case).account
        save_account(writer, dict(fields, BillingCountry="Kuwait"), branch)
        writer.commit()
        assert case.team == "PACS · Zone 3"


def test_returned_case_matches_saved_row(session, ticket):
    """A refresh must not change any field of the returned ticket."""
    case = create_case(session, ticket)
    values = {c.key: getattr(case, c.key) for c in inspect(Case).columns}
    session.refresh(case)
    assert {key: getattr(case, key) for key in values} == values


@pytest.mark.parametrize(
    ("filters", "field"),
    [
        ({"product": "LIS"}, "Product__c"),
        ({"zone": 42}, "Zone__c"),
        ({"status": []}, "Status"),
    ],
)
def test_invalid_filter_before_database(session, filters, field):
    """Validate filter choices before binding any query parameters."""
    with pytest.raises(RecordError) as error:
        list_cases(session, **filters)
    check_error(error.value, "INVALID_FIELD", field)
    assert not session.in_transaction()


@pytest.mark.parametrize("kind", [None, "Problem"])
def test_null_optional_fields(session, ticket, kind):
    """Store nulls as empty and default a null original type to the reported type."""
    optional = {
        "SuppliedName": None,
        "SuppliedEmail": None,
        "ProductVersion__c": None,
        "Description": None,
        "Transcript__c": None,
        "Type": kind,
        "OriginalType__c": None,
        "EscalationReason__c": None,
        "EscalationKey__c": None,
        "Language__c": None,
    }
    case = create_case(session, ticket | optional)
    session.refresh(case)
    expected = dict(optional, OriginalType__c=kind)
    assert {field: getattr(case, field) for field in optional} == expected


@pytest.mark.parametrize("field", ["AccountId", "Product__c", "Subject"])
def test_empty_required_text(session, ticket, field):
    """Treat an empty string as missing, even for a product choice."""
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: ""})
    check_error(error.value, "REQUIRED_FIELD_MISSING", field)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Id", "A" * 18),
        ("CaseNumber", "00001005"),
        ("CreatedDate", "2026-12-24T10:00:00Z"),
        ("Status", "Closed"),
        ("Resolution__c", "Fixed"),
    ],
)
def test_read_only_with_supplied_value(session, ticket, field, value):
    """Refuse populated system and staff fields on a new ticket."""
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: value})
    check_error(error.value, "INSUFFICIENT_ACCESS_OR_READONLY", field)


def test_unknown_column(session, ticket):
    """Reject a field that is neither a column nor a model attribute."""
    with pytest.raises(RecordError) as error:
        create_case(session, dict(ticket, Unknown__c="value"))
    check_error(error.value, "INVALID_FIELD", "Unknown__c")


@pytest.mark.parametrize("account_id", [chr(0xD800), chr(0xDFFF)])
def test_unencodable_account_id(session, ticket, account_id):
    """Name the invalid account when JSON contains an unpaired surrogate."""
    with pytest.raises(RecordError) as error:
        create_case(session, dict(ticket, AccountId=account_id))
    check_error(error.value, "INVALID_FIELD", "AccountId")


def test_other_product_installed(session, cairo, ticket):
    """A branch with RIS can still report a PACS problem."""
    add_asset(session, cairo, "RIS", "5.0")
    case = create_case(session, ticket)
    session.commit()
    assert list_cases(session, product="PACS") == [case]


def test_close_refused_from_in_progress(session, ticket):
    """A refused close must not reset a ticket to Open."""
    case = create_case(session, ticket)
    update_case(session, case, "In progress", None, None)
    with pytest.raises(RecordError) as error:
        update_case(session, case, "Closed", None, "")
    check_error(
        error.value,
        "REQUIRED_FIELD_MISSING",
        "Resolution__c",
        "Enter Resolution before closing the ticket.",
    )
    session.refresh(case)
    assert case.Status == "In progress"


def test_explicit_original_type_survives_edit(session, ticket):
    """Preserve the classification supplied separately by the agent."""
    case = create_case(session, dict(ticket, Type="Problem", OriginalType__c="Problem"))
    update_case(session, case, "Open", "Question", None)
    session.refresh(case)
    assert case.OriginalType__c == "Problem"


def test_newest_first_with_equal_timestamps(session, ticket):
    """Use the higher number first when two tickets share a timestamp."""
    first = create_case(session, ticket)
    second = create_case(session, ticket)
    second.CreatedDate = first.CreatedDate
    session.commit()
    assert list_cases(session) == [second, first]


def test_distinct_keys_allow_identical_reports(session, ticket):
    """Only a repeated escalation key identifies a retry."""
    for value in ("first", "second"):
        create_case(session, dict(ticket, EscalationKey__c=value))
    session.commit()
    assert {c.EscalationKey__c for c in list_cases(session)} == {"first", "second"}


def test_reopen_with_null_resolution(session, ticket):
    """Reopening with no resolution supplied retains the stored solution."""
    case = create_case(session, ticket)
    update_case(session, case, "Closed", None, "Fixed")
    update_case(session, case, "Open", None, None)
    session.refresh(case)
    assert (case.Status, case.Resolution__c) == ("Open", "Fixed")


@pytest.mark.parametrize(
    "field",
    [
        "AccountId",
        "Product__c",
        "Subject",
        "SuppliedName",
        "SuppliedEmail",
        "ProductVersion__c",
        "Description",
        "Transcript__c",
        "Type",
        "OriginalType__c",
        "EscalationReason__c",
        "EscalationKey__c",
        "Language__c",
    ],
)
def test_unencodable_ticket_text_before_database(session, ticket, field):
    """Reject a lone surrogate anywhere in a supplied field before the lookup."""
    session.commit()
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: "a\ud800b"})
    check_error(error.value, "INVALID_FIELD", field)
    assert not session.in_transaction()


def test_unencodable_resolution_before_database(session, ticket):
    """Reject an invalid resolution before loading the ticket."""
    case = create_case(session, ticket)
    session.commit()
    with pytest.raises(RecordError) as error:
        update_case(session, case, "Closed", None, "a\udfffb")
    check_error(
        error.value,
        "INVALID_FIELD",
        "Resolution__c",
        "Resolution contains a character that cannot be saved.",
    )
    assert not session.in_transaction()


def test_unicode_ticket_and_resolution(session, ticket):
    """Keep valid emoji, Arabic and accented text exactly as supplied."""
    text = "  مرحبًا 👋\nCafé  "
    case = create_case(session, dict(ticket, Description=text, Transcript__c=text))
    update_case(session, case, "Closed", None, text)
    session.refresh(case)
    assert case.Description == case.Transcript__c == case.Resolution__c == text


def test_failed_insert_hides_ticket_values(session, ticket):
    """Force a duplicate number and check the database error for ticket data."""
    case = create_case(session, ticket)
    values = dict(
        ticket,
        CaseNumber=case.CaseNumber,
        Description="Demo summary",
        Transcript__c="Demo chat",
        SuppliedEmail="demo@example.org",
    )
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed") as error:
        session.add(Case(**values))
        session.flush()
    message = str(error.value)
    assert all(value not in message for value in values.values())


@pytest.mark.parametrize(
    "field,limit,unit",
    [
        ("Subject", 255, "characters"),
        ("Transcript__c", 131_072, "characters"),
        ("Transcript__c", 2000, "lines"),
    ],
)
def test_create_case_limits(session, ticket, field, limit, unit):
    """Direct callers must get the same limits as connected apps."""
    value = "x" * (limit + 1) if unit == "characters" else "x\n" * limit
    with pytest.raises(RecordError) as error:
        create_case(session, ticket | {field: value})
    check_error(error.value, "INVALID_FIELD", field)
    assert f"{limit} {unit}" in error.value.message


def test_long_agent_text_survives_commit(session, ticket):
    """Keep multilingual text unchanged at each field's exact limit."""
    limits = {
        "Subject": 255,
        "SuppliedName": 80,
        "SuppliedEmail": 80,
        "Description": 32_000,
        "Transcript__c": 131_072,
        "EscalationReason__c": 255,
        "EscalationKey__c": 255,
        "Language__c": 255,
    }
    text = "  مرحبًا 👋\r\nCafé"
    fields = {name: text.ljust(size - 2, "é") + "  " for name, size in limits.items()}
    case = create_case(session, ticket | fields)
    session.commit()
    assert {field: getattr(case, field) for field in fields} == fields


def test_long_resolution_survives_commit(session, ticket):
    """Preserve the entire resolution when closing a ticket."""
    case = create_case(session, ticket)
    resolution = "تم الحل 👋 Café\n" * 10_000
    update_case(session, case, "Closed", None, resolution)
    session.commit()
    assert case.Resolution__c == resolution


def test_failed_update_hides_resolution(session, ticket):
    """Keep the resolution out of a database error during an update."""
    first = create_case(session, ticket)
    second = create_case(session, ticket)
    resolution = "Demo resolution"
    second.Resolution__c = resolution
    second.CaseNumber = first.CaseNumber
    with pytest.raises(IntegrityError, match="UNIQUE constraint failed") as error:
        session.flush()
    assert resolution not in str(error.value)
