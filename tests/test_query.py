"""Read the supported SOQL subset against real SQLite databases."""

import json
import re
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from wardbook.models import open_database
from wardbook.query import run_query
from wardbook.records import (
    RecordError,
    add_asset,
    create_case,
    save_account,
    update_case,
)
from wardbook.setup import load_demo


def assert_named(message, part):
    """Match the whole name or punctuation token."""
    assert re.search(rf"(?<!\w){re.escape(part)}(?!\w)", message)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """Load the seven branches once for all read-only examples."""
    sessions = open_database(tmp_path_factory.mktemp("queries") / "demo.db")
    with sessions.begin() as session:
        load_demo(session, secrets.token_urlsafe())
    with sessions() as session:
        yield session


def test_accounts_by_name(demo):
    """Return only the requested fields in order."""
    answer = run_query(demo, "SELECT Id, Name, Site FROM Account ORDER BY Name")
    assert answer["done"] is True
    assert answer["totalSize"] == len(answer["records"]) == 7
    first = answer["records"][0]
    assert list(first) == ["attributes", "Id", "Name", "Site"]
    assert first["attributes"] == {"type": "Account"}
    assert first["Id"] and first["Name"] == "Acacia Plains Hospital"
    assert first["Site"] == "Main"


def test_old_quay_contract(demo):
    """Read the current zone and expired contract together."""
    (row,) = run_query(
        demo,
        "SELECT Zone__c, ContractActive__c FROM Account "
        "WHERE Name = 'Old Quay Radiology'",
    )["records"]
    assert row["Zone__c"] == "Zone 3"
    assert row["ContractActive__c"] is False


def test_dubai_products(demo):
    """Filter installed versions by related branch."""
    rows = run_query(
        demo,
        "SELECT Product__c, Version__c FROM Asset "
        "WHERE Account.Site = 'Dubai' ORDER BY Product__c ASC",
    )["records"]
    assert [(r["Product__c"], r["Version__c"]) for r in rows] == [
        ("PACS", "4.2.7.880"),
        ("RIS", "4.1.2.310"),
    ]


def test_branch_without_products(session, cairo, fields):
    """Exclude products installed at another branch."""
    other = save_account(session, dict(fields, Site="Alexandria"))
    add_asset(session, other, "RIS", "5.0")
    assert run_query(
        session,
        f"SELECT Product__c, Version__c FROM Asset WHERE AccountId = '{cairo.Id}'",
    ) == {"totalSize": 0, "done": True, "records": []}


def test_key_variant_finds_original_ticket(session, cairo):
    """Reject a retry and return one ticket with the original spelling."""
    values = {"AccountId": cairo.Id, "Product__c": "RIS", "Subject": "Demo"}
    ticket = create_case(session, dict(values, EscalationKey__c="demo-RIS"))
    with pytest.raises(RecordError) as error:
        create_case(session, dict(values, EscalationKey__c="demo-ris"))
    assert error.value.code == "DUPLICATE_VALUE"
    assert error.value.fields == ["EscalationKey__c"]
    (row,) = run_query(
        session,
        "SELECT CaseNumber, EscalationKey__c FROM Case WHERE EscalationKey__c='demo-ris'",
    )["records"]
    assert row["CaseNumber"] == ticket.CaseNumber
    assert row["EscalationKey__c"] == "demo-RIS"


def test_number_by_escalation_key(demo):
    """Find the ticket for one escalation."""
    assert run_query(
        demo, "SELECT CaseNumber FROM Case WHERE EscalationKey__c = 'demo-RIS'"
    )["records"] == [{"attributes": {"type": "Case"}, "CaseNumber": "00001002"}]


@pytest.mark.parametrize("suffix", ["Z", "+02:00", "-08:00"])
def test_closed_since_yesterday(demo, suffix):
    """Return the classification and nested customer for Cedarfall."""
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    result = run_query(
        demo,
        "SELECT Type, OriginalType__c, Account.Name FROM Case "
        f"WHERE Status = 'Closed' AND CreatedDate >= {yesterday}T00:00:00{suffix}",
    )
    assert result["records"] == [
        {
            "attributes": {"type": "Case"},
            "Type": "Problem",
            "OriginalType__c": "Problem",
            "Account": {"attributes": {"type": "Account"}, "Name": "Cedarfall General"},
        }
    ]


@pytest.mark.parametrize(
    ("name", "literal"),
    [
        ("École St. John's", r"ÉCOLE ST. JOHN\'S"),
        ("مدرسة النيل", "مدرسة النيل"),
        ("Straße", "STRASSE"),
        ("École\\East", r"\u00e9cole\\east"),
    ],
)
def test_name_lookup(session, fields, name, literal):
    """Decode SOQL escapes without altering multilingual names."""
    save_account(session, dict(fields, Name=name))
    (row,) = run_query(session, f"SELECT Name FROM Account WHERE Name='{literal}'")[
        "records"
    ]
    assert row["Name"] == name


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ContractEndDate__c", "'tomorrow'"),
        ("ContractEndDate__c", "wrong"),
        ("ContractEndDate__c", "2027-02-30"),
        ("ContractActive__c", "'false'"),
        ("Name", "true"),
        ("Name", "FALSE"),
        ("CreatedDate", "2027-02-30T12:00:00Z"),
        ("CreatedDate", "2027-01-01T12:00:00+01:60"),
        ("CreatedDate", "'today'"),
        ("Account.Name", "false"),
    ],
)
def test_wrong_type(demo, field, value):
    """Identify the field even for impossible calendar values."""
    source = "Asset" if "." in field else "Account"
    with pytest.raises(RecordError) as error:
        run_query(demo, f"SELECT Id FROM {source} WHERE {field} = {value}")
    assert error.value.code == "INVALID_FIELD"
    assert_named(error.value.message, field)
    assert error.value.fields == [field]


@pytest.mark.parametrize(
    ("source", "field"),
    [
        ("Account", "Unknown"),
        ("Account", "_branch_key"),
        ("Case", "Account._branch_key"),
        ("Asset", "Account.password_hash"),
        ("Case", "Staff.username"),
        ("Asset", "AppToken.token_hash"),
        ("Account", "Account.Name"),
        ("Case", "team"),
    ],
)
@pytest.mark.parametrize(
    "pattern",
    [
        "SELECT {field} FROM {source}",
        "SELECT Id FROM {source} WHERE {field} = 'x'",
        "SELECT Id FROM {source} ORDER BY {field}",
    ],
)
def test_unreadable_field(demo, source, field, pattern):
    """Apply the same field list to selection, comparison and ordering."""
    with pytest.raises(RecordError) as error:
        run_query(demo, pattern.format(source=source, field=field))
    assert error.value.code == "INVALID_FIELD"
    assert_named(error.value.message, field)
    assert error.value.fields == [field]


@pytest.mark.parametrize("source", ["Staff", "Contact", "AppToken", "Country"])
def test_unknown_object(demo, source):
    """Name unsupported objects without echoing the request."""
    with pytest.raises(RecordError) as error:
        run_query(demo, f"SELECT Id FROM {source}")
    assert error.value.code == "MALFORMED_QUERY"
    assert_named(error.value.message, source)
    assert "SELECT" not in error.value.message


@pytest.mark.parametrize(
    ("query", "part"),
    [
        ("SELECT Id FROM Account WHERE Name='private' OR Site='Main'", "OR"),
        ("SELECT Id FROM Account WHERE Site LIKE 'Main'", "LIKE"),
        ("SELECT Id FROM Account WHERE Site IN ('Main')", "IN"),
        ("SELECT COUNT(Id) FROM Case", "COUNT"),
        ("SELECT Id, (SELECT Id FROM Asset) FROM Account", "subquery"),
        ("DELETE FROM Account", "DELETE"),
        ("  ", "empty"),
        ("SELECT Id FROM Account ORDER BY Name, Site", ","),
        ("SELECT Id FROM Account LIMIT -1", "-"),
        ("SELECT Id FROM Account; DELETE FROM Account", ";"),
        ("SELECTId FROM Account", "SELECTId"),
        (r"SELECT Name FROM Account WHERE Name='bad\q'", "escape"),
    ],
)
def test_unsupported_syntax(demo, query, part):
    """Report the unsupported part in plain words."""
    with pytest.raises(RecordError) as error:
        run_query(demo, query)
    assert error.value.code == "MALFORMED_QUERY"
    assert_named(error.value.message.lower(), part.lower())
    assert "private" not in error.value.message


@pytest.mark.parametrize(
    "query",
    [
        "SELECT Name FROM Account WHERE Name='\ud800'",
        r"SELECT Name FROM Account WHERE Name='\udfff'",
        "SELECT " + "(" * 5000 + "Id FROM Account",
        "SELECT Id FROM Case LIMIT " + "9" * 5000,
        "SELECT Id FROM Case WHERE Subject='" + "x" * 100000 + "'",
        "SELECT Id FROM Case WHERE " + " AND ".join(["Status='Open'"] * 1100),
    ],
    ids=["unicode", "escape", "nested", "limit", "length", "conditions"],
)
def test_invalid_input(demo, query):
    """Keep parser, encoding and database limits inside the error contract."""
    with pytest.raises(RecordError):
        run_query(demo, query)


@pytest.mark.parametrize(
    ("condition", "count"),
    [("= NuLL", 1), ("!= null", 10), ("!= '5.1.0.96'", 9), ("< '4'", 1)],
)
def test_empty_version(demo, condition, count):
    """Include unknown versions in inequality with a non-null value."""
    answer = run_query(
        demo, f"SELECT Version__c FROM Asset WHERE Version__c {condition}"
    )
    assert answer["totalSize"] == count
    if condition == "= NuLL":
        assert answer["records"][0]["Version__c"] is None


def test_computed_fields(demo):
    """Resolve mixed-case names and use both computations in SQL."""
    (row,) = run_query(
        demo,
        "select account.zone__C, Account.ContractActive__c from ASSET "
        "where Account.Zone__c > 'zone 1' and account.contractactive__c = TRUE "
        "order by Account.Zone__c desc limit 1",
    )["records"]
    assert row["Account"] == {
        "attributes": {"type": "Account"},
        "Zone__c": "Zone 3",
        "ContractActive__c": True,
    }


def test_sort_active(demo):
    """Expired contracts come first in ascending boolean order."""
    (row,) = run_query(
        demo, "SELECT Site FROM Account ORDER BY ContractActive__c LIMIT 1"
    )["records"]
    assert row["Site"] == "Perth"


def test_json_dates(demo):
    """Serialize dates and timestamps before returning the result."""
    today = datetime.now(UTC).date()
    answer = run_query(
        demo,
        "SELECT ContractEndDate__c, CreatedDate FROM Account "
        f"WHERE ContractEndDate__c <= {today}",
    )
    (row,) = json.loads(json.dumps(answer))["records"]
    assert row["ContractEndDate__c"] < str(today)
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+0000", row["CreatedDate"]
    )


def test_text_order_on_second_connection(sessions, fields):
    """Compare and sort by Unicode casefold on a fresh pooled connection."""
    with sessions.begin() as session:
        for name in ["Éz", "éa", "Éb"]:
            save_account(session, dict(fields, Name=name))
    with sessions() as first, sessions() as second:
        first.connection()
        rows = run_query(
            second, "SELECT Name FROM Account WHERE Name > 'Éa' ORDER BY Name"
        )["records"]
        assert [r["Name"] for r in rows] == ["Éb", "Éz"]


def test_single_bound_read(demo):
    """Fetch nested values with one statement and keep literal text out of SQL."""
    statements = []

    @event.listens_for(demo.connection(), "before_cursor_execute")
    def capture(conn, cursor, statement, parameters, context, many):
        """Collect SQL and its separate parameters."""
        statements.append((statement, parameters))

    answer = run_query(
        demo,
        r"SELECT Account.Name, Account.Zone__c FROM Case "
        r"WHERE Subject != 'x\' OR Id != \'y'",
    )
    assert answer["totalSize"] == 3
    ((sql, parameters),) = statements
    assert "x' OR Id != 'y" in parameters and "x' OR" not in sql


def test_read_preserves_transaction(session, cairo):
    """Leave pending edits unflushed and let the caller roll back."""
    cairo.Site = "Pending"
    (row,) = run_query(session, "SELECT Site FROM Account")["records"]
    assert row["Site"] == "Cairo"
    assert cairo in session.dirty
    session.rollback()
    assert run_query(session, "SELECT Site FROM Account")["totalSize"] == 0


def test_boolean_comparison(demo):
    """Use false before true for comparisons as well as sorting."""
    answer = run_query(demo, "SELECT Id FROM Account WHERE ContractActive__c > false")
    assert answer["totalSize"] == 6


@pytest.mark.parametrize(
    ("suffix", "part"),
    [
        ("WHERE Name < null", "null"),
        ("WHERE " + " AND ".join(["Name='a'"] * 101), "conditions"),
        ("WHERE Name =", "ends"),
    ],
)
def test_invalid_condition(demo, suffix, part):
    """Refuse unsupported comparisons and excessive or unfinished conditions."""
    with pytest.raises(RecordError) as error:
        run_query(demo, "SELECT Id FROM Account " + suffix)
    assert error.value.code == "MALFORMED_QUERY"
    assert_named(error.value.message, part)


def test_duplicate_projection(demo):
    """Avoid silently overwriting a JSON field."""
    with pytest.raises(RecordError, match=r"\bName\b") as error:
        run_query(demo, "SELECT Name, name FROM Account")
    assert error.value.code == "MALFORMED_QUERY"


def test_empty_ticket_text(session, cairo):
    """Treat a stored empty optional string as a missing field."""
    create_case(
        session,
        {
            "AccountId": cairo.Id,
            "Product__c": "RIS",
            "Subject": "Demo",
            "Description": "",
        },
    )
    (row,) = run_query(
        session, "SELECT Description FROM Case WHERE Description = null"
    )["records"]
    assert row["Description"] is None


def test_ticket_count_does_not_change_statement_count(session, cairo):
    """Read either one or a thousand tickets and their account in one call."""
    for _ in range(1000):
        create_case(
            session, {"AccountId": cairo.Id, "Product__c": "RIS", "Subject": "Demo"}
        )
    statements = []

    @event.listens_for(session.connection(), "before_cursor_execute")
    def count(conn, cursor, statement, parameters, context, many):
        """Count actual database calls."""
        statements.append(statement)

    for size in (1, 1000):
        result = run_query(
            session,
            "SELECT Id, Account.Id, Account.Zone__c, "
            f"Account.ContractActive__c FROM Case LIMIT {size}",
        )
        assert result["totalSize"] == size
        assert len(statements) == 1
        statements.clear()


def test_all_branches_in_name_order(demo):
    """Keep both Nile Crest branches and sort the entire result."""
    rows = run_query(demo, "SELECT Id, Name, Site FROM Account ORDER BY Name")["records"]
    assert [row["Name"] for row in rows] == [
        "Acacia Plains Hospital",
        "Cedarfall General",
        "Clinique Beaulac",
        "Harborlight Clinic",
        "Nile Crest Hospital",
        "Nile Crest Hospital",
        "Old Quay Radiology",
    ]
    assert {row["Site"] for row in rows[4:6]} == {"Cairo", "Dubai"}
    assert len({row["Id"] for row in rows}) == 7


def test_closed_before_cutoff_is_excluded(demo):
    """Apply the creation cutoff even when status already matches."""
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    result = run_query(
        demo,
        "SELECT CaseNumber FROM Case WHERE Status='Closed' "
        f"AND CreatedDate >= {tomorrow}T00:00:00Z",
    )
    assert result["records"] == []


def test_case_parent_id_ignores_case(session, cairo):
    """Find a ticket by its related account ID regardless of letter case."""
    ticket = create_case(
        session, {"AccountId": cairo.Id, "Product__c": "RIS", "Subject": "Demo"}
    )
    result = run_query(
        session, f"SELECT Id FROM Case WHERE Account.Id='{cairo.Id.swapcase()}'"
    )
    assert [row["Id"] for row in result["records"]] == [ticket.Id]


def test_contract_active_on_last_day(session, cairo):
    """Include today's UTC expiry in active contracts."""
    result = run_query(
        session, "SELECT Id FROM Account WHERE ContractActive__c=true"
    )
    assert [row["Id"] for row in result["records"]] == [cairo.Id]


def test_closed_case_keeps_original_classification(session, cairo):
    """Distinguish a corrected type from the agent's initial decision."""
    ticket = create_case(
        session,
        {
            "AccountId": cairo.Id,
            "Product__c": "RIS",
            "Subject": "Demo",
            "Type": "Question",
        },
    )
    update_case(session, ticket, "Closed", "Problem", "Resolved")
    (row,) = run_query(
        session, "SELECT Type, OriginalType__c FROM Case WHERE Status='Closed'"
    )["records"]
    assert (row["Type"], row["OriginalType__c"]) == ("Problem", "Question")


def test_missing_escalation_key_returns_no_ticket(demo):
    """A retry for an unknown escalation must not show another ticket."""
    result = run_query(
        demo, "SELECT CaseNumber FROM Case WHERE EscalationKey__c='demo-missing'"
    )
    assert result["records"] == []


def test_asset_parent_id_with_indexed_filter(demo):
    """Keep Unicode equality when SQLite starts with a single asset."""
    (asset,) = run_query(demo, "SELECT Id, AccountId FROM Asset LIMIT 1")["records"]
    result = run_query(
        demo,
        f"SELECT Id FROM Asset WHERE Account.Id='{asset['AccountId'].swapcase()}' "
        f"AND Id='{asset['Id']}' ORDER BY Account.Name LIMIT 1",
    )
    assert [row["Id"] for row in result["records"]] == [asset["Id"]]


def test_unreadable_field_length(demo):
    """Bound the field name in both parts of the error."""
    name = "X" * 16000
    with pytest.raises(RecordError) as error:
        run_query(demo, f"SELECT {name} FROM Account")
    assert error.value.code == "INVALID_FIELD"
    assert error.value.message == f"Cannot read field {name[:60]}."
    assert error.value.fields == [name[:60]]


def test_created_date_as_cutoff(demo):
    """Accept a returned timestamp as a lower bound."""
    (row,) = run_query(
        demo, "SELECT CreatedDate FROM Case ORDER BY CreatedDate LIMIT 1"
    )["records"]
    result = run_query(
        demo, f"SELECT Id FROM Case WHERE CreatedDate >= {row['CreatedDate']}"
    )
    assert result["totalSize"] == 3


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-24T24:00:00.000+0000",
        "2026-02-29T09:30:00.000+0000",
        "2026-12-24T09:30:00.00+0000",
        "2026-12-24T09:30:00.000+0100",
        "2026-12-24T09:30:00.000Z",
    ],
)
def test_invalid_returned_time(demo, value):
    """Keep the new timestamp spelling exact and check calendar validity."""
    with pytest.raises(RecordError) as error:
        run_query(demo, f"SELECT Id FROM Case WHERE CreatedDate >= {value}")
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["CreatedDate"]


@pytest.mark.parametrize(
    ("op", "expected"),
    [
        ("=", [1]),
        ("!=", [0, 2]),
        ("<", [0]),
        (">", [2]),
        ("<=", [0, 1]),
        (">=", [1, 2]),
    ],
)
def test_returned_time_between_adjacent_milliseconds(session, cairo, op, expected):
    """Keep the exact millisecond and operator when reusing a returned time."""
    tickets = []
    for index in range(3):
        ticket = create_case(
            session, {"AccountId": cairo.Id, "Product__c": "RIS", "Subject": "Demo"}
        )
        ticket.CreatedDate = datetime(2026, 12, 24, 9, 30, 0, 123000 + index * 1000)
        tickets.append(ticket)
    session.flush()
    (row,) = run_query(
        session, f"SELECT CreatedDate FROM Case WHERE Id='{tickets[1].Id}'"
    )["records"]
    rows = run_query(
        session,
        f"SELECT Id FROM Case WHERE CreatedDate {op} {row['CreatedDate']} "
        "ORDER BY CreatedDate",
    )["records"]
    assert [r["Id"] for r in rows] == [tickets[i].Id for i in expected]


def test_retry_preserves_original_ticket(session, cairo):
    """Keep the original report when a retry changes the ticket content."""
    values = {
        "AccountId": cairo.Id,
        "Product__c": "RIS",
        "Subject": "Original",
        "EscalationKey__c": " École ",
    }
    original = create_case(session, values)
    session.commit()
    retry = dict(values, Subject="Changed", EscalationKey__c=" éCOLE ")
    with pytest.raises(RecordError) as error:
        create_case(session, retry)
    assert error.value.code == "DUPLICATE_VALUE"
    session.commit()
    (row,) = run_query(
        session,
        "SELECT Id, Subject, EscalationKey__c FROM Case WHERE EscalationKey__c=' éCOLE '",
    )["records"]
    assert row["Id"] == original.Id
    assert row["Subject"] == "Original"
    assert row["EscalationKey__c"] == " École "


def test_demo_users(demo):
    """Match each branch to its numeric capacity, including the unknown one."""
    rows = run_query(demo, "SELECT BillingCountry, ConcurrentUsers__c FROM Account")[
        "records"
    ]
    assert {r["BillingCountry"]: r["ConcurrentUsers__c"] for r in rows} == {
        "Egypt": 120,
        "United Arab Emirates": 45,
        "France": 30,
        "United States": 80,
        "Lebanon": None,
        "Kenya": 12,
        "Australia": 15,
    }


def test_users_filter_and_order(demo):
    """Compare and sort by number, with 120 after 80."""
    rows = run_query(
        demo,
        "SELECT Name, Site FROM Account WHERE ConcurrentUsers__c > 30 ORDER BY ConcurrentUsers__c",
    )["records"]
    assert [(r["Name"], r["Site"]) for r in rows] == [
        ("Nile Crest Hospital", "Dubai"),
        ("Cedarfall General", "Main"),
        ("Nile Crest Hospital", "Cairo"),
    ]


def test_users_inequality(demo):
    """Keep unknown counts when excluding a particular number."""
    rows = run_query(
        demo,
        "SELECT ConcurrentUsers__c FROM Account WHERE ConcurrentUsers__c != 30 ORDER BY ConcurrentUsers__c",
    )["records"]
    assert [r["ConcurrentUsers__c"] for r in rows] == [None, 12, 15, 45, 80, 120]


@pytest.mark.parametrize("source, count", [("Asset", 2), ("Case", 1)])
def test_parent_users(demo, source, count):
    """Read Dubai's capacity through both parent joins."""
    rows = run_query(
        demo,
        f"SELECT Account.ConcurrentUsers__c FROM {source} WHERE Account.ConcurrentUsers__c = 45",
    )["records"]
    assert [r["Account"]["ConcurrentUsers__c"] for r in rows] == [45] * count


@pytest.mark.parametrize(
    "literal",
    [
        "'many'",
        "'25'",
        "2.5",
        "true",
        "9223372036854775808",
        "-9223372036854775809",
        "0009223372036854775808",
        "-0009223372036854775809",
        pytest.param("9" * 5000, id="long"),
    ],
)
def test_invalid_users_literal(demo, literal):
    """Explain the numeric syntax before binding invalid or oversized integers."""
    with pytest.raises(RecordError) as error:
        run_query(demo, f"SELECT Id FROM Account WHERE ConcurrentUsers__c = {literal}")
    assert error.value.code == "INVALID_FIELD"
    assert error.value.fields == ["ConcurrentUsers__c"]
    assert "whole number without quotes" in error.value.message
    assert "30" in error.value.message
    if len(literal) >= 19:
        assert "too large" in error.value.message


@pytest.mark.parametrize(
    "comparison, expected",
    [
        ("= 0000000000000000000030", [30]),
        ("> -0009223372036854775808", [12, 15, 30, 45, 80, 120]),
        ("< 0009223372036854775807", [12, 15, 30, 45, 80, 120]),
        pytest.param("= " + "0" * 5000 + "30", [30], id="padded"),
        pytest.param("> " + "0" * 5000, [12, 15, 30, 45, 80, 120], id="zeros"),
        pytest.param("< -" + "0" * 5000 + "30", [], id="negative"),
    ],
)
def test_padded_users_literal(demo, comparison, expected):
    """Ignore leading zeros while preserving the sign of a numeric filter."""
    rows = run_query(
        demo,
        f"SELECT ConcurrentUsers__c FROM Account WHERE ConcurrentUsers__c {comparison} "
        "ORDER BY ConcurrentUsers__c",
    )["records"]
    assert [row["ConcurrentUsers__c"] for row in rows] == expected
