"""Staff ticket pages on independent copies of the demo."""

import re
import secrets
from html import unescape
from shutil import copyfile

import pytest
from fastapi.testclient import TestClient

from wardbook.models import open_database
from wardbook.setup import load_demo
from wardbook.web import create_app

BEIRUT = "/tickets/00001001"
DUBAI = "/tickets/00001002"
MAIN = "/tickets/00001003"


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """Hash the ten demo logins once."""
    path = tmp_path_factory.mktemp("tickets") / "wardbook.db"
    password = secrets.token_urlsafe()
    with open_database(path).begin() as db:
        load_demo(db, password)
    return path, password


@pytest.fixture
def login(tmp_path, demo):
    """Return the real landing page with a signed-in browser."""
    path, password = demo
    copyfile(path, tmp_path / "wardbook.db")
    with TestClient(
        create_app(tmp_path), headers={"Origin": "http://testserver"}
    ) as client:

        def sign_in(user):
            """Follow the sign-in redirect."""
            page = client.post(
                "/sign-in", data={"username": user, "password": password}
            )
            return client, page

        yield sign_in


@pytest.fixture
def engineer(login):
    """Start on the Beirut team."""
    return login("pacs2")[0]


def visible(html):
    """Read text between tags, excluding attributes."""
    return " ".join(
        unescape(
            re.sub("<[^>]+>", "", html.replace("</div>", " ").replace("</dt>", " "))
        ).split()
    )


def rows(page):
    """Pair visible list rows with the links they contain."""
    assert page.status_code == 200
    return [
        (re.search('href="(/tickets/[0-9]+)"', row)[1], visible(row))
        for row in re.findall(r"<(?:li|tr)>(.*?)</(?:li|tr)>", page.text, re.DOTALL)
        if "<th" not in row
    ]


def selections(page):
    """Read the explicitly selected option of each filter."""
    return re.findall(r'<option value="([^"]+)" selected>', page.text)


@pytest.mark.parametrize(
    ("user", "path", "team", "branch"),
    [
        ("pacs2", BEIRUT, "PACS", "Beirut"),
        ("ris3", DUBAI, "RIS", "Dubai"),
        ("erp1", MAIN, "ERP", "Main"),
    ],
)
def test_team(login, user, path, team, branch):
    """Sign-in and home open only this engineer's team."""
    client, page = login(user)
    for result in (page, client.get("/")):
        assert result.url.path == "/tickets"
        assert selections(result) == [team, "Zone " + user[-1], "All"]
        assert "<h1>Your team</h1>" in result.text
        assert facts(result) == {"Product team": team, "Zone": "Zone " + user[-1]}
        [(link, row)] = rows(result)
        assert link == path and branch in row and path.split("/")[-1] in row
        assert '<a href="/tickets" aria-current="page">Tickets</a>' in result.text


def test_empty_team(login):
    """Give engineers a way out of an empty list."""
    _, page = login("ris1")
    assert rows(page) == []
    assert "No tickets for this team" in visible(page.text.split("</form>")[-1])


def test_manager(login):
    """The all-teams login sees exactly the three demo tickets."""
    _, page = login("manager")
    assert "<h1>All teams</h1>" in page.text
    assert not facts(page)
    assert [link for link, _ in rows(page)] == [MAIN, DUBAI, BEIRUT]
    assert selections(page) == ["All"] * 3


def assert_enabled(form):
    """Catch unavailable controls, including disabled fieldsets and options."""
    blocked = re.findall(
        r"<[^>]+\s(?:disabled|readonly|hidden|inert)(?=[\s=>])[^>]*>",
        form,
        re.IGNORECASE,
    )
    assert not blocked


def assert_choices(form, name, choices):
    """Match the visible labels and submitted values within the named select."""
    select = re.search(rf'<select name="{name}"[^>]*>(.*?)</select>', form, re.DOTALL)
    assert select, name
    options = re.findall(r'<option value="([^"]*)"[^>]*>(.*?)</option>', select[1])
    assert sorted(options) == sorted((choice, choice) for choice in choices)


def test_sign_in_controls(tmp_path):
    """The sign-in used by all team checks must be possible through the form."""
    page = TestClient(create_app(tmp_path)).get("/sign-in")
    form = re.search(r'<form method="post"[^>]*>(.*?)</form>', page.text, re.DOTALL)[1]
    assert_enabled(form)
    assert '<input name="username"' in form
    assert '<input name="password" type="password"' in form
    assert "<button>Sign in</button>" in form


def test_filter_controls(engineer):
    """All choices must be available before submitting the filter request."""
    page = engineer.get("/tickets")
    form = re.search(r'<form class="filters"[^>]*>(.*?)</form>', page.text, re.DOTALL)[
        1
    ]
    assert_enabled(form)
    assert_choices(form, "product", ["All", "PACS", "RIS", "ERP"])
    assert_choices(form, "zone", ["All", "Zone 1", "Zone 2", "Zone 3"])
    assert_choices(form, "status", ["All", "Open", "In progress", "Closed"])
    assert "<button>Filter tickets</button>" in form


def test_filters(engineer):
    """Each filter applies independently, including explicit All."""
    filters = {"product": "RIS", "zone": "Zone 3", "status": "In progress"}
    page = engineer.get("/tickets", params=filters)
    assert selections(page) == list(filters.values())
    assert rows(page) == [
        (
            DUBAI,
            "00001002 Worklist shows yesterday's patients Nile Crest Hospital Dubai RIS Zone 3 In progress",
        )
    ]
    for field, value in zip(filters, ["PACS", "Zone 1", "Open"]):
        assert not rows(engineer.get("/tickets", params={**filters, field: value}))
        repeated = engineer.get("/tickets", params=[(field, value)] * 2)
        assert repeated.status_code == 422 and 'role="alert"' in repeated.text
        invalid = engineer.get("/tickets", params={field: "unknown"})
        assert invalid.status_code == 422 and 'role="alert"' in invalid.text
        assert "No tickets for this team" not in invalid.text
    all_teams = engineer.get("/tickets?product=All&zone=All&status=All")
    assert selections(all_teams) == ["All"] * 3
    assert [link for link, _ in rows(all_teams)] == [MAIN, DUBAI, BEIRUT]


def body(page):
    """Exclude navigation, document title, chat and edit controls."""
    assert page.status_code == 200
    main = re.search(r"<main>(.*?)</main>", page.text, re.DOTALL)[1]
    return re.sub(r"<(form|details|fieldset)\b.*?</\1>", "", main, flags=re.DOTALL)


def facts(page):
    """Associate displayed values with their own labels."""
    result = {
        label: visible(value)
        for label, value in re.findall(
            r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", body(page), re.DOTALL
        )
    }
    summary = re.search(r"<h2>Summary</h2>(.*?)</section>", body(page), re.DOTALL)
    if summary:
        result["Summary"] = visible(summary[1])
    return result


def profile_link(page):
    """Require a customer link in the ticket itself."""
    return re.search(r'href="(/customers/[^"]+)"', body(page))[1]


def status_pill(status):
    """Require the same color class and text on the list and ticket."""
    color = status.replace(" ", "-")
    return f'<strong class="status {color}">{status}</strong>'


def test_status_and_profile(engineer):
    """Show status and follow links in both directions for one branch only."""
    page = engineer.get("/tickets?product=All&zone=All")
    for path, status in [(BEIRUT, "Open"), (DUBAI, "In progress"), (MAIN, "Closed")]:
        assert dict(rows(page))[path].endswith(status)
        ticket = engineer.get(path)
        assert status_pill(status) in body(page)
        assert status_pill(status) in body(ticket)
        profile = engineer.get(profile_link(ticket))
        assert rows(profile) == [
            (
                path,
                visible(re.search("<h1>(.*?)</h1>", body(ticket), re.DOTALL)[1])
                + " Ticket number "
                + path.split("/")[-1]
                + " Status "
                + status,
            )
        ]
        assert '<a href="/customers" aria-current="page">' in profile.text


def test_empty_profile(engineer):
    """Cairo must not inherit the other Nile Crest branch's ticket."""
    listing = engineer.get("/customers?q=Cairo")
    path = re.search(r'href="(/customers/[^"]+)"', listing.text.split("<tbody>")[1])[1]
    page = engineer.get(path)
    assert not rows(page)
    assert "No tickets for this branch" in visible(body(page))


def test_beirut(engineer):
    """Read every design field, including the original classification."""
    page = engineer.get(BEIRUT)
    text = visible(body(page))
    assert "Ticket 00001001" in text and "Open" in text
    assert "Viewer closes by itself" in text
    link = re.search(r'<a href="/customers/[^"]+">(.*?)</a>', body(page), re.DOTALL)
    assert visible(link[1]) == "Harborlight Clinic"
    assert "Lebanon" in text and "Active" in text
    assert facts(page) == {
        "Summary": "يغلق عارض الصور عند فتح أي دراسة على جهاز واحد، حتى بعد إعادة تشغيله.",
        "Customer": "Harborlight Clinic",
        "Branch": "Beirut",
        "Country": "Lebanon",
        "Contract status": "Active",
        "Contract end date": page.context["account"].ContractEndDate__c.strftime(
            "%d %b %Y"
        ),
        "Product team": "PACS",
        "Zone": "Zone 2",
        "Name": "ريما نادر",
        "Email": "rima@harborlight.example",
        "Product": "PACS",
        "Version": "unknown",
        "Status": "Open",
        "Type": "Problem",
        "Original type": "Problem",
        "Why a ticket": "not_grounded",
        "Escalation key": "demo-PACS",
        "Language": "Arabic",
        "Resolution": "No resolution yet",
    }
    chat = re.search(
        r"<details open>\s*<summary><h2>Chat</h2></summary>(.*?)</details>",
        page.text,
        re.DOTALL,
    )[1]
    assert re.findall('<div dir="auto">(.*?)</div>', chat) == [
        "ريما: كل ما افتح دراسة بيسكّر العارض لحاله.",
        "الدعم: عم تصير على كل الأجهزة؟",
        "ريما: بس على جهاز الاستقبال، حتى بعد ما أعدت تشغيله.",
    ]


def test_current_branch(engineer):
    """Read current routing and contract but keep the reported version."""
    from datetime import date

    from wardbook.models import Account
    from wardbook.records import change_version, save_account

    account_id = profile_link(engineer.get(DUBAI)).split("/")[-1]
    with engineer.app.state.sessions.begin() as db:
        account = db.get(Account, account_id)
        save_account(
            db,
            {
                "Name": account.Name,
                "Site": account.Site,
                "BillingCountry": "France",
                "ContractEndDate__c": date(2000, 1, 1),
            },
            account,
        )
        for asset in account.assets:
            change_version(db, asset, "9.9")
    page = engineer.get(DUBAI)
    assert facts(page)["Product team"] == "RIS" and facts(page)["Zone"] == "Zone 2"
    assert facts(page)["Product"] == "RIS" and facts(page)["Version"] == "4.1.2.310"
    assert "France" in visible(body(page)) and "Expired" in visible(body(page))
    assert DUBAI in dict(rows(engineer.get("/tickets?product=RIS")))


def test_script(engineer):
    """Render markup literally in the summary and the expandable transcript."""
    from wardbook.records import create_case

    script = "<script>alert(1)</script>"
    account_id = profile_link(engineer.get(BEIRUT)).split("/")[-1]
    with engineer.app.state.sessions.begin() as db:
        case = create_case(
            db,
            {
                "AccountId": account_id,
                "Product__c": "PACS",
                "Subject": script,
                "Description": script,
                "Transcript__c": script,
                "Language__c": "xyz",
            },
        )
        path = "/tickets/" + case.CaseNumber
    page = engineer.get(path)
    assert "<script>" not in page.text + engineer.get("/tickets").text
    assert facts(page)["Summary"] == script
    assert facts(page)["Language"] == "xyz"
    assert '<dd><bdi dir="auto">xyz</bdi></dd>' in body(page)
    assert facts(page)["Type"] == "Unknown"
    chat = re.search("<details open>(.*?)</details>", page.text, re.DOTALL)[1]
    assert script in visible(chat)


def test_not_found(engineer):
    """A missing number has a visible recovery page."""
    page = engineer.get("/tickets/99999999")
    assert page.status_code == 404 and "<h1>Not found</h1>" in page.text


def edit_form(page):
    """Inspect only the ticket's own form."""
    path = re.search(r'<div class="card path">(.*?)</div>', page.text, re.DOTALL)[1]
    assert path.count('form="update"') == 4
    assert '<button form="update">Save ticket</button>' in path
    return (
        path
        + re.search(
            r'<form method="post" id="update"[^>]*>(.*?)</form>', page.text, re.DOTALL
        )[1]
    )


def edit(page, status="Open", kind="Problem", resolution=""):
    """Use the revision that came with this copy of the ticket."""
    return {
        "revision": re.search('name="revision" value="([^"]+)"', edit_form(page))[1],
        "Status": status,
        "Type": kind,
        "Resolution__c": resolution,
    }


@pytest.mark.parametrize("path", [BEIRUT, DUBAI, MAIN])
def test_editable_choices(engineer, path):
    """Every saved status must still allow a correction or reopening."""
    form = edit_form(engineer.get(path))
    assert_enabled(form)
    assert_choices(form, "Type", ["Question", "Problem"])
    for status in ("Open", "In progress", "Closed"):
        assert re.search(
            rf'<input type="radio" name="Status" value="{status}"[^>]*>\s*{status}</label>',
            form,
        )
    assert '<textarea name="Resolution__c"' in form
    assert "<button>Save ticket</button>" in form


def test_controls(engineer):
    """Only status, type and resolution are editable."""
    page = engineer.get(BEIRUT)
    form = edit_form(page)
    assert re.findall(r'name="([^"]+)"', form) == [
        "Status",
        "Status",
        "Status",
        "revision",
        "Type",
        "Resolution__c",
    ]
    assert re.findall(r'type="radio" name="Status" value="([^"]+)"', form) == [
        "Open",
        "In progress",
        "Closed",
    ]
    assert 'value="Open" checked' in form
    assert '<select name="Type"' in form and 'value="Question"' in form
    assert 'value="Problem" selected' in form
    assert '<textarea name="Resolution__c"' in form
    assert "<button>Save ticket</button>" in form
    assert facts(page)["Product"] == "PACS" and facts(page)["Version"] == "unknown"


def test_save(engineer):
    """Reread each transition and the corrected type from storage."""
    for status, resolution in [
        ("In progress", "Testing"),
        ("Closed", "Fixed\n\nتم"),
        ("Open", ""),
    ]:
        data = edit(engineer.get(BEIRUT), status, "Question", resolution)
        result = engineer.post(BEIRUT, data=dict(data, Product__c="RIS"))
        assert result.history[0].status_code == 303 and result.url.path == BEIRUT
        for page in (result, engineer.get(BEIRUT)):
            assert status_pill(status) in body(page)
            assert facts(page)["Type"] == "Question"
            assert facts(page)["Original type"] == "Problem"
            assert facts(page)["Resolution"] == (
                "Testing" if status == "In progress" else "Fixed تم"
            )
            assert (
                facts(page)["Product"] == "PACS" and facts(page)["Version"] == "unknown"
            )


def test_clear_draft(engineer):
    """Clearing an open ticket's resolution removes the saved draft."""
    draft = edit(engineer.get(BEIRUT), resolution="Testing")
    saved = engineer.post(BEIRUT, data=draft)
    assert facts(saved)["Resolution"] == "Testing"
    cleared = engineer.post(BEIRUT, data=edit(saved, resolution=""))
    assert facts(cleared)["Resolution"] == "No resolution yet"
    assert facts(engineer.get(BEIRUT))["Resolution"] == "No resolution yet"


def test_refused_close(engineer):
    """Keep rejected inputs but roll back all edits together."""
    page = engineer.get(BEIRUT)
    result = engineer.post(BEIRUT, data=edit(page, "Closed", "Question", "  "))
    assert result.status_code == 422
    alert = re.search(r'<p role="alert"[^>]*>(.*?)</p>', result.text)[1]
    assert visible(alert) == "Enter Resolution before closing the ticket."
    form = edit_form(result)
    assert 'value="Closed" checked' in form and 'value="Question" selected' in form
    assert "  </textarea>" in form
    assert body(engineer.get(BEIRUT)) == body(page)


@pytest.mark.parametrize(
    "change",
    [{"Status": "In progress"}, {"Type": "Question"}, {"Resolution__c": "First"}],
)
def test_stale_edit(engineer, change):
    """A stale form cannot overwrite even one field changed by a colleague."""
    data = edit(engineer.get(BEIRUT))
    saved = engineer.post(BEIRUT, data={**data, **change})
    late = engineer.post(
        BEIRUT, data=dict(data, Status="Closed", Resolution__c="Second")
    )
    assert late.status_code == 409 and "changed" in visible(late.text)
    assert "Second" in visible(late.text) and "Save ticket" not in late.text
    unsaved = late.text.split("<h2>Unsaved changes</h2>")[1]
    assert (
        visible(unsaved.split("</dl>")[0])
        == "Status Closed Type Problem Resolution Second"
    )
    assert body(engineer.get(BEIRUT)) == body(saved)


@pytest.mark.parametrize("field", ["Status", "Type"])
def test_invalid_choice(engineer, field):
    """Show a refused choice as text without losing the resolution."""
    page = engineer.get(BEIRUT)
    data = edit(page, resolution="One\n\nTwo")
    data[field] = "<invalid>"
    result = engineer.post(BEIRUT, data=data)
    assert result.status_code == 422
    assert "<invalid>" not in result.text
    assert "<invalid>" in visible(edit_form(result))
    assert "One\n\nTwo</textarea>" in edit_form(result)
    assert body(engineer.get(BEIRUT)) == body(page)


@pytest.mark.parametrize("target", ["ticket", "customer", "product"])
def test_refusal_keeps_checked_revision(engineer, monkeypatch, target):
    """Commit a colleague's edit immediately after the refused save releases its lock."""
    from wardbook.models import Account
    from wardbook.records import change_version, update_case
    from wardbook.web import find_ticket

    sessions = engineer.app.state.sessions
    branch = profile_link(engineer.get(BEIRUT))
    if target == "ticket":
        path = BEIRUT
        data = edit(engineer.get(path), "Closed", "Question")
        correction = {"Resolution__c": "My fix"}
    elif target == "customer":
        path = branch + "/edit"
        data = {
            "Name": "Harborlight Clinic",
            "Site": "Beirut",
            "BillingCountry": "Lebanon",
            "ContractEndDate__c": "bad date",
        }
        correction = {"ContractEndDate__c": "2030-01-01"}
    else:
        path = branch
        data = {"action": "change", "Product__c": "PACS", "Version__c": "bad version"}
        correction = {"Version__c": "5.0"}

    def revisions(page):
        """Collect every revision actually offered to the browser."""
        return set(re.findall('name="revision" value="([^"]+)"', page.text))

    (checked,) = revisions(engineer.get(path))
    data["revision"] = checked
    rollback = sessions.class_.rollback

    def rollback_then_save(session):
        """Use another database transaction before rendering resumes."""
        rollback(session)
        with sessions.begin() as db:
            if target == "ticket":
                update_case(
                    db,
                    find_ticket(db, "00001001"),
                    "In progress",
                    "Problem",
                    "Colleague",
                )
            else:
                account = db.get(Account, branch.split("/")[-1])
                change_version(db, account.assets[0], "6.0")

    with monkeypatch.context() as patch:
        patch.setattr(sessions.class_, "rollback", rollback_then_save)
        refused = engineer.post(path, data=data)
    assert refused.status_code == 422
    current = engineer.get(path)
    assert revisions(current) and checked not in revisions(current)
    assert revisions(refused) == {checked}
    retry = engineer.post(path, data={**data, **correction})
    assert retry.status_code == 409 and "changed" in visible(retry.text)
    assert revisions(engineer.get(path)) == revisions(current)


@pytest.mark.parametrize("profile", [False, True])
def test_ticket_list_columns(engineer, profile):
    """Inspect every ticket SELECT, including any lazy loads while rendering."""
    from sqlalchemy import event

    path = profile_link(engineer.get(BEIRUT)) if profile else "/tickets"
    statements = []
    with engineer.app.state.sessions() as db:
        engine = db.get_bind()

    def capture(conn, cursor, statement, parameters, context, many):
        """Keep the selected columns only."""
        if 'FROM "Case"' in statement:
            statements.append(statement.split("FROM")[0])

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert BEIRUT in dict(rows(engineer.get(path)))
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    (columns,) = statements
    expected = ["CaseNumber", "Subject", "Status"]
    if not profile:
        expected.extend(["Name", "Site", "Product__c", "Zone"])
    assert re.findall(r'\."([^"]+)"', columns) == expected


@pytest.mark.parametrize("chat", ["\n\n", "  first\r\n\r\n  تم\n"])
def test_stored_chat(engineer, chat):
    """Keep even leading, trailing and blank-only lines in a transcript."""
    from wardbook.records import create_case

    profile = profile_link(engineer.get(BEIRUT))
    with engineer.app.state.sessions.begin() as db:
        case = create_case(
            db,
            {
                "AccountId": profile.split("/")[-1],
                "Product__c": "PACS",
                "Subject": "Line breaks",
                "Transcript__c": chat,
            },
        )
        path = "/tickets/" + case.CaseNumber
    transcript = (
        engineer.get(path).text.split("<details open>")[1].split("</details>")[0]
    )
    assert re.findall('<div dir="auto">(.*?)</div>', transcript) == chat.replace(
        "\r\n", "\n"
    ).split("\n")


@pytest.mark.parametrize(
    "path", ["/customers?q=Beirut", "/tickets", "/tickets?product=PACS"]
)
def test_removed_country(login, path):
    """Keep the branch and its ticket visible when their zone disappears."""
    from wardbook.models import Country

    client, _ = login("manager")
    with client.app.state.sessions.begin() as db:
        db.delete(db.get(Country, "Lebanon"))
    page = client.get(path)
    assert page.status_code == 200
    (row,) = [
        r for r in re.findall("<tr>(.*?)</tr>", page.text, re.DOTALL) if "Beirut" in r
    ]
    assert 'data-label="Zone">unknown</td>' in row
    if path.startswith("/tickets"):
        assert BEIRUT in row
        assert BEIRUT not in client.get("/tickets?zone=Zone+2").text
        detail = client.get(BEIRUT)
        expected = ["unknown", "unknown"]
    else:
        assert "Lebanon" in row
        detail = client.get(re.search(r'href="(/customers/[^"]+)"', row)[1])
        expected = ["unknown"]
    assert detail.status_code == 200
    assert re.findall(r"<dt>Zone</dt>\s*<dd>(.*?)</dd>", detail.text) == expected
