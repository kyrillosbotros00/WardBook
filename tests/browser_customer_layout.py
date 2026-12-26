"""Run with uv run --with playwright python -m pytest tests/browser_customer_layout.py."""

import secrets

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from wardbook.access import add_staff
from wardbook.models import open_database
from wardbook.records import add_asset, save_account
from wardbook.web import create_app


@pytest.fixture
def username():
    """Use an engineer unless the test supplies another staff name."""
    return "pacs2"


@pytest.fixture
def profile_page(tmp_path, fields, request, username):
    """Render a customer page and its stylesheet in Chrome."""
    password = secrets.token_urlsafe()
    with open_database(tmp_path / "wardbook.db").begin() as db:
        add_staff(db, username, password, "PACS", "2")
        account = save_account(db, dict(fields, ConcurrentUsers__c=1000000))
        add_asset(db, account, "PACS", "5.0")
        path = f"/customers/{account.Id}"
    with TestClient(
        create_app(tmp_path), headers={"Origin": "http://testserver"}
    ) as client:
        client.post("/sign-in", data={"username": username, "password": password})
        view = getattr(request, "param", "profile")
        paths = {"profile": path, "edit": path + "/edit", "new": "/customers/new"}
        html = client.get(paths[view]).text
        css = client.get("/static/style.css").text
    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_content(html)
        page.add_style_tag(content=css)
        yield page
        browser.close()


@pytest.mark.parametrize("width", [390, 560, 736, 737, 1280])
def test_edit_stays_put(profile_page, width):
    """Opening the editor must leave its trigger under the pointer."""
    profile_page.set_viewport_size({"width": width, "height": 780})
    edit = profile_page.locator(".product summary")
    before = edit.bounding_box()
    edit.click()
    assert profile_page.locator(".product input[name=Version__c]").is_visible()
    assert edit.bounding_box() == before
    edit.click()
    assert not profile_page.locator(".product input[name=Version__c]").is_visible()


@pytest.mark.parametrize("width", [390, 560, 736, 737, 1280])
def test_separator_stays_with_customer(profile_page, width):
    """Keep the branch in its own labelled field, with no dangling separator."""
    page = profile_page
    page.set_viewport_size({"width": width, "height": 780})
    for name, site in (("Nile Crest Hospital", "Cairo"), ("W" * 120, "Main")):
        page.locator("h1 bdi").first.evaluate("(e, name) => e.textContent = name", name)
        assert page.locator("h1").inner_text() == name
        branch = page.locator('dt:text-is("Branch") + dd bdi')
        if site == "Main":
            branch.evaluate("e => e.textContent = 'Main'")
        assert branch.inner_text() == site
        assert branch.is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width", [390, 560, 736, 737, 1280])
def test_customer_words_stay_whole(profile_page, width):
    """Compare the first and last letter of every word that fits a line."""
    profile_page.set_viewport_size({"width": width, "height": 780})
    split = []
    for name in (
        "Alexandria University Children Hospital",
        "École Internationale Française du Caire Nouveau",
        "مستشفى النيل التخصصي للأطفال بالإسكندرية",
        "W" * 120,
    ):
        split.extend(
            profile_page.locator("h1").evaluate(
                r"""(heading, name) => {
                const customer = heading.querySelector('bdi');
                customer.textContent = name;

                const range = document.createRange();
                function line(node, index) {
                    range.setStart(node, index);
                    range.setEnd(node, index + 1);
                    return range.getBoundingClientRect().top;
                }
                const measure = document.createElement('span');
                measure.style.cssText = 'position:absolute; white-space:nowrap';
                heading.append(measure);
                const broken = [];
                for (const match of name.matchAll(/\S+/g)) {
                    measure.textContent = match[0];
                    if (measure.offsetWidth <= heading.clientWidth &&
                        line(customer.firstChild, match.index) !==
                        line(customer.firstChild, match.index + match[0].length - 1))
                        broken.push(match[0]);
                }
                measure.remove();
                if (heading.innerText !== name) broken.push(heading.innerText);
                return broken;
            }""",
                name,
            )
        )
        assert profile_page.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )
    assert not split


@pytest.mark.parametrize(
    "profile_page, expected",
    [("profile", None), ("edit", "1000000"), ("new", "")],
    indirect=["profile_page"],
)
@pytest.mark.parametrize("width", [390, 1280])
def test_users_layout(profile_page, expected, width):
    """Check the profile count and both the blank and populated forms."""
    page = profile_page
    page.set_viewport_size({"width": width, "height": 780})
    if expected is None:
        label = page.get_by_text("Concurrent users", exact=True)
        value = page.get_by_text("1,000,000", exact=True)
    else:
        name = page.get_by_label("Customer name").bounding_box()
        branch = page.get_by_label("Branch name").bounding_box()
        assert (name["y"] == branch["y"]) == (width == 1280)
        assert (name["x"] == branch["x"]) == (width == 390)
        label = page.locator("label").filter(has_text="Concurrent users")
        value = page.get_by_label("Concurrent users")
        assert label.locator("small").is_visible()
        assert "digits only" in label.inner_text().lower()
        assert value.is_visible()
        assert value.input_value() == expected
        assert value.get_attribute("inputmode") == "numeric"
        assert value.evaluate("el => el.type") == "text"
    for element in (label, value):
        assert element.is_visible()
        assert element.evaluate("el => el.scrollWidth <= el.clientWidth")
        box = element.bounding_box()
        assert 0 <= box["x"] < box["x"] + box["width"] <= width
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("username,initial", [("أحمد", "أ"), ("équipe", "É")])
def test_avatar(profile_page, username, initial):
    """Read the staff initial and the full bidirectional username."""
    page = profile_page
    assert page.locator(".avatar").inner_text() == initial
    assert page.locator("header bdi").inner_text() == username


@pytest.mark.parametrize("width", [390, 1280])
def test_long_staff_name(profile_page, width):
    """Keep the wordmark whole while a long username wraps beside it."""
    page = profile_page
    page.set_viewport_size({"width": width, "height": 780})
    page.locator("header bdi").evaluate("e => e.textContent='W'.repeat(120)")
    assert page.locator(".brand").evaluate(
        "e => e.clientHeight <= Math.ceil(parseFloat(getComputedStyle(e).lineHeight))"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
