"""Staff pages using real cookies, forms and SQLite files."""

import re
import secrets
from datetime import UTC, datetime
from html import unescape

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from wardbook.access import add_staff
from wardbook.models import Account, Staff, open_database
from wardbook.records import save_account
from wardbook.setup import load_demo, next_year
from wardbook.web import create_app

BROWSER = {"Origin": "http://testserver"}


def login(client, password):
    """Start a real staff session."""
    response = client.post("/sign-in", data={"username": "pacs2", "password": password})
    assert response.url.path == "/tickets"
    return response.history[0]


@pytest.fixture(scope="module")
def school():
    """Use next year's contract date even on leap day."""
    return {
        "Name": "École St. John's",
        "Site": "Main",
        "BillingCountry": "France",
        "ContractEndDate__c": next_year(datetime.now(UTC).date()).isoformat(),
    }


@pytest.fixture(scope="module")
def demo(tmp_path_factory, school):
    """Share one sign-in for read-only checks."""
    folder = tmp_path_factory.mktemp("demo")
    password = secrets.token_urlsafe()
    with open_database(folder / "wardbook.db").begin() as session:
        load_demo(session, password)
        for name in (school["Name"], "مستشفى النيل", "100%_Care"):
            save_account(
                session,
                dict(school, Name=name, ContractEndDate__c=datetime.now(UTC).date()),
            )
    with TestClient(create_app(folder), headers=BROWSER) as client:
        login(client, password)
        yield client


@pytest.fixture
def staff(tmp_path):
    """Isolate edits and session revocation."""
    password = secrets.token_urlsafe()
    with open_database(tmp_path / "wardbook.db").begin() as session:
        add_staff(session, "pacs2", password, "PACS", "2")
    with TestClient(create_app(tmp_path), headers=BROWSER) as client:
        yield client, password


@pytest.fixture
def editor(staff):
    """Sign in without demo records."""
    client, password = staff
    login(client, password)
    return client


@pytest.fixture
def profile(editor, school):
    """Create a branch through the form."""
    return editor.post("/customers/new", data=school)


def revision(page):
    """Submit the same revision a browser received."""
    return re.search('name="revision" value="([^"]+)"', page.text)[1]


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/customers",
        "/customers/new",
        "/customers/a",
        "/customers/a/edit",
        "/future",
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_sign_in_required(tmp_path, path, method):
    """Even newly registered pages require sign-in."""
    app = create_app(tmp_path)
    app.add_api_route("/future", lambda: "private", methods=[method])
    response = TestClient(app, headers=BROWSER).request(
        method, path, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/sign-in"


def test_same_login_error(staff):
    """An unknown username and wrong password get identical pages."""
    client, _ = staff
    wrong, unknown = [
        client.post(
            "/sign-in", data={"username": name, "password": secrets.token_urlsafe()}
        )
        for name in ("pacs2", "unknown")
    ]
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.text == unknown.text
    assert "Check your username and password" in wrong.text


def test_session_cookie_and_logout(staff):
    """A copied cookie stops working after POST sign-out."""
    client, password = staff
    cookie = login(client, password).headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "samesite=lax", "max-age=43200"))
    assert client.get("/sign-out").status_code == 405
    replay = TestClient(client.app, cookies=client.cookies)
    assert replay.get("/customers").status_code == 200
    assert client.post("/sign-out").url.path == "/sign-in"
    assert replay.get("/customers").url.path == "/sign-in"


def test_restart(editor, tmp_path):
    """A new app rejects the old browser session."""
    other = TestClient(create_app(tmp_path), cookies=editor.cookies)
    assert other.get("/customers").url.path == "/sign-in"


def test_removed_staff(editor, tmp_path):
    """A missing account clears the browser session."""
    with open_database(tmp_path / "wardbook.db").begin() as session:
        session.delete(session.get(Staff, "pacs2"))
    assert editor.get("/customers").url.path == "/sign-in"
    assert not editor.cookies


def test_large_form(staff):
    """Even valid credentials cannot sign in with an oversized form."""
    client, password = staff
    response = client.post(
        "/sign-in",
        data={"username": "pacs2", "password": password, "extra": "a" * 65536},
    )
    assert response.status_code == 413
    assert "Shorten" in response.text
    assert not client.cookies


def test_create_active_profile(profile):
    """Display the saved branch, calculated zone and active contract."""
    assert profile.status_code == 200
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", profile.text, re.DOTALL)[1]
    names = re.findall(r'<bdi dir="auto">([^<]+)</bdi>', heading)
    assert [unescape(name) for name in names] == ["École St. John's"]
    assert '<dt>Branch</dt><dd><bdi dir="auto">Main</bdi></dd>' in profile.text
    assert "<dt>Country</dt><dd>France</dd>" in profile.text
    assert "<dt>Zone</dt><dd>Zone 2</dd>" in profile.text
    assert "Active" in profile.text


def test_old_quay_expired(demo):
    """Read the expired demo contract on its profile."""
    page = demo.get("/customers", params={"q": "Old Quay"})
    path = re.search(
        'href="(/customers/[^"]+)"[^>]*>\\s*<bdi[^>]*>Old Quay', page.text
    )[1]
    assert "Expired" in demo.get(path).text


def test_duplicate_keeps_input(editor, profile, school):
    """A duplicate preserves every typed field."""
    data = dict(
        school, Name=" ÉCOLE  St. John's ", Site=" main ", BillingCountry="Egypt"
    )
    result = editor.post("/customers/new", data=data)
    assert result.status_code == 409
    assert "This customer already has a branch with that name." in result.text
    for value in data.values():
        assert f'value="{value}"' in unescape(result.text)
    assert 'value="Egypt" selected' in result.text


def test_invalid_date(editor, school):
    """An impossible date stays visible and creates nothing."""
    result = editor.post(
        "/customers/new", data=dict(school, ContractEndDate__c="2027-02-29")
    )
    assert result.status_code == 422
    assert "valid contract end date" in result.text
    assert "2027-02-29" in result.text
    assert "École" not in editor.get("/customers").text


def test_stale_customer_edit(editor, profile, school):
    """A second submission cannot replace a newer correction."""
    path = profile.url.path + "/edit"
    form = dict(school, revision=revision(editor.get(path)))
    assert "Paris" in editor.post(path, data=dict(form, Site="Paris")).text
    stale = editor.post(path, data=dict(form, Name="Correction"))
    assert stale.status_code == 409
    assert "changed" in stale.text and "Correction" in stale.text
    saved = editor.get(profile.url).text
    assert "Paris" in saved and "Correction" not in saved


def test_deleted_customer(editor, profile, school, tmp_path):
    """A deleted profile cannot be recreated by a late form."""
    with open_database(tmp_path / "wardbook.db").begin() as session:
        session.delete(session.scalar(select(Account)))
    result = editor.post(
        profile.url.path + "/edit", data=dict(school, revision=revision(profile))
    )
    assert result.status_code == 404 and "Not found" in result.text


def product(client, page, action="add", **fields):
    """Send one product action from the displayed profile."""
    return client.post(
        page.url.path, data=dict(action=action, revision=revision(page), **fields)
    )


def assert_products(page, **expected):
    """Match each displayed name and version before the closed edit form."""
    rows = re.findall(
        r'<div class="product [A-Z]+">\s*<svg[^>]*>.*?</svg>\s*'
        r"<dl><dt>Product</dt><dd>([^<]+)</dd></dl>\s*"
        r'<dl><dt>Version</dt><dd><bdi dir="auto">([^<]*)</bdi></dd></dl>',
        page.text,
        re.DOTALL,
    )
    assert sorted(rows) == sorted(expected.items())
    assert page.text.count('<div class="product ') == len(expected)


def test_product_lifecycle(editor, school):
    """Show each installation, a correction and removal."""
    profile = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c="25"))
    pacs = product(editor, profile, Product__c="PACS", Version__c="5.0.3.1123")
    assert_products(pacs, PACS="5.0.3.1123")
    both = product(editor, pacs, Product__c="RIS", Version__c="")
    assert_products(both, PACS="5.0.3.1123", RIS="unknown")
    updated = product(editor, both, "change", Product__c="PACS", Version__c="6.0")
    assert_products(updated, PACS="6.0", RIS="unknown")
    assert "5.0.3.1123" not in updated.text
    removed = product(editor, updated, "remove", Product__c="RIS")
    assert_products(removed, PACS="6.0")
    assert "unknown" not in removed.text
    assert_users(removed, "25")


def test_available_products(editor, profile):
    """Offer only missing products."""
    page = product(editor, profile, Product__c="PACS")
    assert re.findall('<option value="([^"]+)"', page.text) == ["RIS", "ERP"]
    assert '<option value="RIS">RIS</option>' in page.text
    assert '<option value="ERP">ERP</option>' in page.text


def test_stale_product(editor, profile):
    """A removed installation cannot be edited from an old page."""
    page = product(editor, profile, Product__c="RIS")
    product(editor, page, "remove", Product__c="RIS")
    result = product(editor, page, "change", Product__c="RIS", Version__c="4.0")
    assert result.status_code == 409 and "changed" in result.text
    assert "4.0" in result.text
    assert "4.0" not in editor.get(profile.url).text


def test_escaped_form_values(editor, school):
    """Markup remains text in names and rejected version attributes."""
    value = '"><script>alert(1)</script>'
    page = editor.post("/customers/new", data=dict(school, Name=value))
    for response in (
        page,
        editor.get(page.url.path + "/edit"),
        editor.get("/customers"),
    ):
        assert "<script>" not in response.text and value in unescape(response.text)
    result = product(editor, page, Product__c="RIS", Version__c=value)
    assert result.status_code == 422 and "A version looks like" in result.text
    assert "<script>" not in result.text and value in unescape(result.text)
    assert 'value="RIS" selected' in result.text


@pytest.mark.parametrize(
    ("term", "expected", "count"),
    [
        ("nile", "Nile Crest Hospital", 2),
        ("CAIRO", "Cairo", 1),
        ("egypt", "Cairo", 1),
        ("john's", "École St. John's", 1),
        ("ÉCOLE", "École St. John's", 1),
        ("مستشفى", "مستشفى النيل", 1),
        ("%", "100%_Care", 1),
        ("_", "100%_Care", 1),
    ],
)
def test_literal_search(demo, term, expected, count):
    """Match only branches containing the literal case-folded search."""
    page = demo.get("/customers", params={"q": term})
    rows = re.findall(
        r'<tr>\s*<td [^>]*><a href="/customers/[^"]+">(.*?)</a></td>\s*<td [^>]*>(.*?)</td>',
        page.text,
        re.DOTALL,
    )
    assert len(rows) == count
    assert all(
        expected in unescape(branch if expected == "Cairo" else name)
        for name, branch in rows
    )


def test_database_unavailable(editor, tmp_path):
    """A storage failure gives a retry message without database details."""
    with open_database(tmp_path / "wardbook.db").begin() as session:
        session.connection().exec_driver_sql('DROP TABLE "Account"')
    response = editor.get("/customers")
    assert response.status_code == 503
    assert "Try again" in response.text and "sqlite" not in response.text.lower()


def test_server_expiry(editor):
    """An expired server session cannot be revived with a live cookie."""
    sessions = editor.app.state.logins
    key, (username, _) = next(iter(sessions.items()))
    sessions[key] = (username, 0)
    assert editor.get("/customers").url.path == "/sign-in"
    assert not editor.cookies


def test_chunked_form_limit(staff):
    """Enforce the same bound without a declared body length."""
    client, _ = staff
    response = client.post(
        "/sign-in",
        content=iter([b"username=", b"a" * 65536]),
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert "Shorten" in response.text


def test_stale_add_keeps_version(editor, profile):
    """A competing installation must not redirect an edit to another product."""
    product(editor, profile, Product__c="PACS", Version__c="5.0")
    late = product(editor, profile, Product__c="PACS", Version__c="4.9")
    assert late.status_code == 409
    assert "4.9" in late.text and "5.0" in late.text
    assert 'value="4.9"' not in late.text


def test_failed_edit_keeps_profile(editor, profile, school):
    """A conflicting rename does not save the country or date either."""
    editor.post("/customers/new", data=dict(school, Site="Paris"))
    path = profile.url.path + "/edit"
    form = dict(
        school,
        Site="Paris",
        BillingCountry="Egypt",
        ContractEndDate__c="2001-01-01",
        revision=revision(profile),
    )
    result = editor.post(path, data=form)
    assert result.status_code == 409
    assert (
        'value="Egypt" selected' in result.text and 'value="2001-01-01"' in result.text
    )
    saved = editor.get(profile.url).text
    assert "<dt>Country</dt><dd>France</dd>" in saved
    assert (
        "<dt>Zone</dt><dd>Zone 2</dd>" in saved
        and "Active" in saved
        and "Main" in saved
    )


def test_current_team(demo):
    """The next page can read its signed-in staff member's filters."""
    staff = demo.get("/customers").context["request"].state.staff
    assert (staff.username, staff.product, staff.zone) == ("pacs2", "PACS", "Zone 2")


def test_simultaneous_edits(editor, profile, school):
    """Only one of two conflicting writes from the same revision commits."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    gate = Barrier(2)
    path = profile.url.path + "/edit"

    def update(site):
        """Submit both requests with the same displayed revision."""
        data = dict(school, Site=site, revision=revision(profile))
        gate.wait()
        return editor.post(path, data=data, follow_redirects=False).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(update, ["Paris", "Lyon"]))
    assert sorted(results) == [303, 409]
    assert ["Paris", "Lyon"][results.index(303)] in editor.get(profile.url).text


def test_sign_in_form(tmp_path):
    """Staff can enter both credentials on the public sign-in page."""
    page = TestClient(create_app(tmp_path)).get("/sign-in")
    assert page.status_code == 200
    assert '<form method="post"' in page.text
    assert 'name="username"' in page.text
    assert 'name="password" type="password"' in page.text


def test_arabic_search_direction(demo):
    """The query, customer and branch each choose their own direction."""
    page = demo.get("/customers", params={"q": "مستشفى"})
    assert re.search(r'<input[^>]*name="q"[^>]*dir="auto"', page.text)
    assert '<bdi dir="auto">مستشفى النيل</bdi>' in page.text
    assert '<bdi dir="auto">Main</bdi>' in page.text


def test_product_buttons(editor, profile):
    """The visible buttons submit the actions used by the product tests."""
    page = product(editor, profile, Product__c="PACS")
    for action, label in (
        ("change", "Save version"),
        ("remove", "Remove"),
        ("add", "Add product"),
    ):
        assert re.search(
            rf'<button [^>]*name="action" value="{action}"[^>]*>{label}</button>',
            page.text,
        )


def test_compact_date(editor, school):
    """A real date still needs the separators shown on the form."""
    compact = school["ContractEndDate__c"].replace("-", "")
    data = dict(school, ContractEndDate__c=compact)
    response = editor.post("/customers/new", data=data)
    assert response.status_code == 422
    assert "YYYY-MM-DD" in response.text and compact in response.text


def test_elapsed_session(editor):
    """A past nonzero deadline also expires a session."""
    from time import monotonic

    sessions = editor.app.state.logins
    key, (username, _) = next(iter(sessions.items()))
    sessions[key] = (username, monotonic() - 1)
    assert editor.get("/customers").url.path == "/sign-in"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "null"},
        {"Origin": "http://testserver:8001"},
        {"Origin": "https://testserver"},
        {"Origin": "http://elsewhere.example"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://testserver"},
        {"Sec-Fetch-Site": "same-origin", "Origin": "null"},
        {"Origin": "https://testserver", "X-Forwarded-Proto": "https"},
    ],
)
def test_foreign_forms(editor, school, headers):
    """Block browser writes before any staff or sign-in route."""
    for path in ("/customers/new", "/sign-in", "/sign-out"):
        response = editor.post(
            path, data=school, headers=headers, follow_redirects=False
        )
        assert response.status_code == 403
    assert "École" not in editor.get("/customers").text
    assert editor.get("/customers").url.path == "/customers"


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE", "PUT"])
def test_future_write(editor, method):
    """Apply origin checks to new routes too."""
    editor.app.add_api_route("/future", lambda: "saved", methods=[method])
    assert (
        editor.request(method, "/future", headers={"Origin": "null"}).status_code == 403
    )


def test_https_origin(staff):
    """Use the effective HTTPS scheme supplied by the trusted server."""
    client, password = staff
    with TestClient(
        client.app,
        base_url="https://example.org:8001",
        headers={"Origin": "https://example.org:8001", "Sec-Fetch-Site": "same-origin"},
    ) as secure:
        assert "secure" in login(secure, password).headers["set-cookie"].lower()
        assert (
            secure.post(
                "/sign-out", headers={"Origin": "http://example.org:8001"}
            ).status_code
            == 403
        )


def test_refused_product_choice(editor, profile):
    """A rejected product must require an explicit new selection."""
    result = product(editor, profile, Product__c="Other", Version__c="5.0")
    assert result.status_code == 422
    assert 'value="5.0"' in result.text
    assert '<option value="" selected' in result.text
    assert '<select name="Product__c" required' in result.text


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_logout(editor, chunked):
    """Reject an oversized request before revoking the session."""
    body = b"x" * 65537
    response = editor.post("/sign-out", content=iter([body]) if chunked else body)
    assert response.status_code == 413
    assert editor.get("/customers").url.path == "/customers"


@pytest.mark.parametrize(
    ("path", "method", "status"),
    [("/missing", "GET", 404), ("/sign-out", "GET", 405), ("/sign-in", "POST", 415)],
)
def test_html_errors(editor, path, method, status):
    """Keep the staff shell and HTTP semantics on standard errors."""
    response = editor.request(method, path)
    assert response.status_code == status
    assert "<h1>" in response.text
    if path != "/sign-in":
        assert "Sign out" in response.text
    if status == 405:
        assert "POST" in response.headers["allow"]


def test_replaced_login(staff):
    """Signing in again revokes the previous cookie."""
    client, password = staff
    login(client, password)
    old = TestClient(client.app, cookies=client.cookies)
    login(client, password)
    assert old.get("/customers").url.path == "/sign-in"
    assert client.get("/customers").url.path == "/customers"


def test_browser_headers(editor):
    """Protect redirects, CSS, rendered pages and errors."""
    for path in ("/", "/static/style.css", "/customers", "/missing"):
        headers = editor.get(path, follow_redirects=False).headers
        assert headers["x-frame-options"] == "DENY"
        assert headers["x-content-type-options"] == "nosniff"
        for rule in (
            "default-src 'none'",
            "style-src 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
            "base-uri 'none'",
        ):
            assert rule in headers["content-security-policy"]


def test_password_concurrency(tmp_path):
    """Keep a blocked verifier or thread cleanup from hanging pytest."""
    from multiprocessing import get_context

    process = get_context("spawn").Process(
        target=_check_password_concurrency, args=(tmp_path,)
    )
    process.start()
    process.join(15)
    if process.is_alive():
        process.kill()
        process.join()
        pytest.fail("test_password_concurrency timed out after 15 seconds")
    assert process.exitcode == 0, "Password concurrency check failed"


def _check_password_concurrency(folder):
    """Hold two real checks open while loading the customer page."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from wardbook.access import check_password

    ready = threading.Barrier(7)
    both_started = threading.Event()
    resume = threading.Event()
    active = peak = 0

    def observe(frame, event, arg):
        """Count overlapping entries in the real verifier."""
        nonlocal active, peak
        if frame.f_code is check_password.__code__:
            if event == "call":
                active += 1
                peak = max(active, peak)
                if active == 2:
                    both_started.set()
                resume.wait()
            elif event == "return":
                active -= 1

    def attempt():
        """Perform a normal unsuccessful login."""
        ready.wait()
        return editor.post(
            "/sign-in",
            data={"username": "unknown", "password": secrets.token_urlsafe()},
        ).status_code

    password = secrets.token_urlsafe()
    with open_database(folder / "wardbook.db").begin() as session:
        add_staff(session, "pacs2", password, "PACS", "2")
    with (
        TestClient(create_app(folder), headers=BROWSER) as editor,
        ThreadPoolExecutor(6) as pool,
    ):
        login(editor, password)
        threading.setprofile_all_threads(observe)
        attempts = [pool.submit(attempt) for _ in range(6)]
        try:
            ready.wait()
            assert both_started.wait(3), f"Expected two checks, saw {active}"
            assert active == 2
            assert editor.app.state.password_slots.locked(), "More than two slots"
            assert editor.get("/customers", follow_redirects=False).status_code == 200
            assert active == 2
        finally:
            resume.set()
        assert all(task.result() == 401 for task in attempts)
        assert peak == 2


def test_trusted_https_proxy(staff):
    """Only a trusted proxy can supply the browser-facing scheme."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    client, password = staff
    proxy = ProxyHeadersMiddleware(client.app, trusted_hosts="127.0.0.1")
    headers = {"Origin": "https://example.org", "X-Forwarded-Proto": "https"}
    with TestClient(
        proxy, base_url="http://example.org", client=("127.0.0.1", 8800)
    ) as browser:
        response = browser.post(
            "/sign-in",
            headers=headers,
            data={"username": "pacs2", "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "secure" in response.headers["set-cookie"].lower()
        response = browser.post(
            "/sign-in", headers=dict(headers, Origin="http://example.org")
        )
        assert response.status_code == 403


def test_two_password_slots(tmp_path):
    """Keep capacity for two checks even when the workers run sequentially."""
    import asyncio

    slots = create_app(tmp_path).state.password_slots

    async def check_capacity():
        """Check both permits without waiting for a worker to start."""
        assert not slots.locked()
        async with slots:
            assert not slots.locked()
            async with slots:
                assert slots.locked()

    asyncio.run(check_capacity())


def test_missing_sign_in_origin(staff):
    """Valid credentials alone cannot start a browser session."""
    client, password = staff
    with TestClient(client.app) as program:
        response = program.post(
            "/sign-in",
            data={"username": "pacs2", "password": password},
            follow_redirects=False,
        )
        assert response.status_code == 403
        assert not program.cookies


@pytest.mark.parametrize("path", ["/customers/new", "/sign-out"])
def test_missing_staff_origin(editor, school, path):
    """A cookie alone cannot save or end a session."""
    with TestClient(editor.app, cookies=editor.cookies) as program:
        response = program.post(path, data=school, follow_redirects=False)
        assert response.status_code == 403
    page = editor.get("/customers")
    assert page.url.path == "/customers" and "École" not in page.text


def test_fetch_site_alone(editor, school):
    """A same-origin fetch signal suffices when Origin is absent."""
    with TestClient(
        editor.app, cookies=editor.cookies, headers={"Sec-Fetch-Site": "same-origin"}
    ) as browser:
        assert "École" in browser.post("/customers/new", data=school).text


def test_unexpected_failure(editor, school, caplog):
    """An unexpected exception gives a protected page and a sanitized server log."""

    @editor.app.post("/failure")
    async def fail_save(request: Request):
        """Raise an exception whose message contains submitted text."""
        form = await request.form()
        raise RuntimeError(form["Name"])

    with TestClient(
        editor.app,
        cookies=editor.cookies,
        headers=BROWSER,
        raise_server_exceptions=False,
    ) as browser:
        response = browser.post("/failure", data=school)
    assert response.status_code == 500
    assert "<h1>" in response.text and "Try again" in response.text
    assert "RuntimeError" not in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert (
        response.headers["Content-Security-Policy"]
        == editor.get("/customers").headers["Content-Security-Policy"]
    )
    assert "RuntimeError" in caplog.text and "fail_save" in caplog.text
    assert re.search(r"test_customer_pages\.py:\d+", caplog.text)
    assert "École" not in caplog.text + response.text


def test_library_failure_location(editor, caplog):
    """Include the application call site when rendering fails inside Jinja."""
    from wardbook.web import render

    @editor.app.get("/missing-template")
    def missing_template(request: Request):
        """Request an absent template to exercise a library exception."""
        return render(request, "absent")

    assert editor.get("/missing-template").status_code == 500
    assert "TemplateNotFound" in caplog.text
    assert re.search(
        r"loaders\.py:\d+ get_source from web\.py:\d+ render", caplog.messages[-1]
    )
    assert "absent" not in caplog.text


def assert_users(page, value):
    """Match the profile value under its own label."""
    assert page.status_code == 200
    assert re.search(rf"<dt>Concurrent users</dt>\s*<dd>{value}</dd>", page.text)


def assert_users_input(page, value):
    """Check the actual input including original spaces."""
    field = re.search(r'<input [^>]*name="ConcurrentUsers__c"[^>]*>', page.text)
    assert field and f'value="{value}"' in field[0]


def test_users_restart(staff, tmp_path, school):
    """A saved count survives a fresh app and login."""
    client, password = staff
    login(client, password)
    page = client.post("/customers/new", data=dict(school, ConcurrentUsers__c=" 25 "))
    assert_users(page, "25")
    with TestClient(create_app(tmp_path), headers=BROWSER) as restarted:
        login(restarted, password)
        assert_users(restarted.get(page.url.path), "25")


def test_users_unknown(editor, school):
    """An empty count is unknown and editable as blank."""
    page = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c=""))
    assert_users(page, "unknown")
    assert_users_input(editor.get(page.url.path + "/edit"), "")


@pytest.mark.parametrize(
    "changes", [[("40", "40"), ("", "unknown")], [("1", "1"), ("1000000", "1,000,000")]]
)
def test_users_edit(editor, school, changes):
    """Show plain digits on edit and grouped digits on the profile."""
    page = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c="25"))
    path = page.url.path + "/edit"
    assert_users_input(editor.get(path), "25")
    for typed, displayed in changes:
        data = dict(school, revision=revision(page), ConcurrentUsers__c=typed)
        page = editor.post(path, data=data)
        assert_users(page, displayed)
        assert_users_input(editor.get(path), typed)


@pytest.mark.parametrize(
    "typed",
    [
        "0",
        "-5",
        "2.5",
        "many",
        "٢٥",
        "1000001",
        pytest.param("9" * 5000, id="long"),
        " 0040 ",
    ],
)
def test_users_refused(editor, school, typed):
    """Keep the submission even when a different field caused the refusal."""
    page = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c="25"))
    data = dict(school, revision=revision(page), ConcurrentUsers__c=typed)
    if typed == " 0040 ":
        data["ContractEndDate__c"] = "bad"
    result = editor.post(page.url.path + "/edit", data=data)
    assert result.status_code == 422
    if typed != " 0040 ":
        assert "Enter a whole number from 1 to 1,000,000." in result.text
    assert_users_input(result, typed)
    assert_users(editor.get(page.url.path), "25")


def test_users_conflict(editor, school):
    """Changing only the count invalidates a colleague's open form."""
    page = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c="25"))
    path = page.url.path + "/edit"
    first, second = editor.get(path), editor.get(path)
    data = dict(school, revision=revision(first), ConcurrentUsers__c="40")
    assert editor.post(path, data=data).status_code == 200
    stale = dict(
        school, revision=revision(second), Site="Other", ConcurrentUsers__c="25"
    )
    result = editor.post(path, data=stale)
    assert result.status_code == 409
    assert "This profile changed" in result.text
    assert_users_input(result, "25")
    assert_users(editor.get(page.url.path), "40")


def test_product_change_blocks_stale_count(editor, school):
    """A product edit invalidates a count-only submission."""
    page = editor.post("/customers/new", data=dict(school, ConcurrentUsers__c="25"))
    path = page.url.path + "/edit"
    stale = dict(school, revision=revision(editor.get(path)), ConcurrentUsers__c="40")
    product(editor, page, Product__c="PACS", Version__c="5.0")
    result = editor.post(path, data=stale)
    assert result.status_code == 409
    assert_users_input(result, "40")
    current = editor.get(page.url.path)
    assert_users(current, "25")
    assert_products(current, PACS="5.0")
