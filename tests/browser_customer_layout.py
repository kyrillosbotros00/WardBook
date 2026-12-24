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
def profile_page(tmp_path, fields):
    """Render the actual Cairo profile and stylesheet in Chrome."""
    password = secrets.token_urlsafe()
    with open_database(tmp_path / "wardbook.db").begin() as db:
        add_staff(db, "pacs2", password, "PACS", "2")
        account = save_account(db, fields)
        add_asset(db, account, "PACS", "5.0")
        path = f"/customers/{account.Id}"
    with TestClient(create_app(tmp_path)) as client:
        client.post("/sign-in", data={"username": "pacs2", "password": password})
        html = client.get(path).text
        css = client.get("/static/style.css").text
    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_content(html)
        page.add_style_tag(content=css)
        yield page
        browser.close()


def test_edit_stays_put(profile_page):
    """Opening the editor must leave its trigger under the pointer."""
    profile_page.set_viewport_size({"width": 1280, "height": 780})
    edit = profile_page.locator(".product summary")
    before = edit.bounding_box()
    edit.click()
    assert profile_page.locator(".product input[name=Version__c]").is_visible()
    assert edit.bounding_box() == before


def test_separator_stays_with_customer(profile_page):
    """The separator cannot start a line on the narrow profile."""
    profile_page.set_viewport_size({"width": 390, "height": 780})
    assert profile_page.locator("h1").evaluate("""heading => {
        const text = heading.childNodes[1];
        const dot = text.data.indexOf('·');
        const range = document.createRange();
        range.setStart(text, dot);
        range.setEnd(text, dot + 1);
        return range.getBoundingClientRect().left > heading.getBoundingClientRect().left + 1;
    }""")
