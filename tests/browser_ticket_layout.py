"""Run with uv run --with playwright python -m pytest tests/browser_ticket_layout.py."""

import secrets
import socket
from threading import Thread

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from wardbook.models import open_database
from wardbook.setup import load_demo
from wardbook.web import create_app


@pytest.fixture(scope="module")
def browser_page(tmp_path_factory, request):
    """Sign in to a private demo server using local Chrome."""
    folder = tmp_path_factory.mktemp("browser")
    password = secrets.token_urlsafe()
    with pytest.MonkeyPatch.context() as env, socket.socket() as sock:
        env.setenv("WARDBOOK_DATA", str(folder))
        with open_database(folder / "wardbook.db").begin() as db:
            load_demo(db, password)
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(folder), access_log=False))
        thread = Thread(target=server.run, args=([sock],), daemon=True)
        thread.start()
        try:
            with sync_playwright() as engine:
                browser = engine.chromium.launch(channel="chrome")
                page = browser.new_page(base_url=url)
                page.set_default_timeout(10000)
                page.goto("/")
                page.get_by_label("Username").fill(getattr(request, "param", "manager"))
                page.get_by_label("Password").fill(password)
                page.get_by_role("button", name="Sign in").click()
                page.wait_for_url("**/tickets")
                yield page
                browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


def fits(page):
    """No horizontal scrolling, including the edit form."""
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def check_words(page, selector):
    """Check the first and last letters of each ordinary word."""
    label = page.locator(selector).first
    for name in (
        "Alexandria University Children Hospital",
        "École Internationale Française du Caire Nouveau",
        "مستشفى النيل التخصصي للأطفال بالإسكندرية",
        "W" * 120,
    ):
        broken = label.evaluate(
            r"""(element, name) => {
            element.textContent = name;
            const range = document.createRange();
            function top(i) {
                range.setStart(element.firstChild, i);
                range.setEnd(element.firstChild, i + 1);
                return range.getBoundingClientRect().top;
            }
            return Array.from(name.matchAll(/\S+/g))
                .filter(m => m[0].length < 120 &&
                    top(m.index) !== top(m.index + m[0].length - 1))
                .map(m => m[0]);
        }""",
            name,
        )
        assert not broken
        fits(page)


@pytest.mark.parametrize("width", [390, 560, 736, 737, 1280])
def test_pages(browser_page, width):
    """Read the list, both languages and the branch at each breakpoint."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto("/tickets")
    assert page.locator("li .status").all_inner_texts() == [
        "Closed",
        "In progress",
        "Open",
    ]
    fits(page)
    check_words(page, "li a bdi")
    check_words(page, "li span bdi")
    page.get_by_label("Product").select_option("RIS")
    page.get_by_label("Zone").select_option("Zone 3")
    page.get_by_label("Status").select_option("In progress")
    page.get_by_role("button", name="Filter tickets").click()
    page.wait_for_url("**/tickets?product=RIS*")
    assert page.locator("li .status").all_inner_texts() == ["In progress"]
    page.get_by_role("link", name="00001002", exact=False).click()
    page.wait_for_url("**/tickets/00001002")
    assert page.locator("main .status").inner_text() == "In progress"
    fits(page)
    page.goto("/tickets/00001001")
    assert page.locator("main .status").inner_text() == "Open"
    assert page.locator("input:checked").input_value() == "Open"
    assert (
        page.locator(".lines div").first.evaluate("e => getComputedStyle(e).direction")
        == "rtl"
    )
    toggle = page.get_by_text("Chat", exact=True)
    chat = page.locator("details .lines")
    assert not chat.is_visible()
    before = toggle.bounding_box()
    toggle.click()
    assert chat.is_visible() and toggle.bounding_box() == before
    assert chat.locator("div").count() == 3
    assert chat.locator("div").evaluate_all("els => els.every(e => e.dir === 'auto')")
    chat.locator("div").first.evaluate("e => e.textContent = 'W'.repeat(12000)")
    fits(page)
    toggle.click()
    assert not chat.is_visible() and toggle.bounding_box() == before
    check_words(page, "h1 bdi")
    check_words(page, "main a bdi")
    page.locator("main a").first.click()
    page.wait_for_url("**/customers/*")
    assert page.locator("li .status").inner_text() == "Open"
    check_words(page, "li a bdi")
    fits(page)


def test_back_restores_filters(browser_page):
    """Back should restore the filters that produced the visible tickets."""
    page = browser_page
    page.goto("/tickets")
    page.get_by_label("Product").select_option("RIS")
    page.get_by_label("Zone").select_option("Zone 3")
    page.get_by_label("Status").select_option("In progress")
    page.get_by_role("button", name="Filter tickets").click()
    page.wait_for_url("**/tickets?product=RIS*")
    assert page.locator("li .status").all_inner_texts() == ["In progress"]
    page.go_back()
    assert page.locator("li .status").all_inner_texts() == [
        "Closed",
        "In progress",
        "Open",
    ]
    for label in ("Product", "Zone", "Status"):
        assert page.get_by_label(label).input_value() == "All"


def test_multiline(browser_page):
    """Save mixed-direction text and verify the empty line takes space."""
    page = browser_page
    page.goto("/tickets/00001003")
    text = "تم\n\nVerified"
    page.get_by_label("Resolution").fill(text)
    page.get_by_role("button", name="Save ticket").click()
    page.locator("dd").get_by_text("Verified", exact=True).wait_for()
    lines = page.locator("dd .lines").last.locator("div")
    assert lines.all_text_contents() == text.split("\n")
    assert lines.evaluate_all("els => els.map(e => getComputedStyle(e).direction)") == [
        "rtl",
        "ltr",
        "ltr",
    ]
    assert lines.nth(1).bounding_box()["height"] > 0


@pytest.mark.parametrize("browser_page", ["pacs2"], indirect=True, scope="module")
@pytest.mark.parametrize(
    ("path", "expected", "count"),
    [
        ("/tickets", ["PACS", "Zone 2", "All"], 1),
        ("/tickets?product=All&zone=All&status=All", ["All"] * 3, 3),
    ],
)
def test_back_as_engineer(browser_page, path, expected, count):
    """Back distinguishes the engineer's team from an explicit all-teams link."""
    page = browser_page
    page.goto(path)
    labels = ["Product", "Zone", "Status"]
    for label, choice in zip(labels, ["RIS", "Zone 3", "In progress"]):
        page.get_by_label(label).select_option(choice)
    page.get_by_role("button", name="Filter tickets").click()
    page.wait_for_url("**/tickets?product=RIS*")
    assert "Dubai" in page.locator("li").inner_text()
    page.go_back()
    assert page.locator("li").count() == count
    assert "Beirut" in page.locator("ul").inner_text()
    assert [page.get_by_label(label).input_value() for label in labels] == expected


def test_back_customer_search(browser_page):
    """Back restores the query that produced the visible branch."""
    page = browser_page
    page.goto("/customers?q=Cairo")
    search = page.get_by_role("searchbox")
    search.fill("Dubai")
    page.get_by_role("button", name="Search").click()
    page.wait_for_url("**/customers?q=Dubai")
    page.go_back()
    assert "Cairo" in page.locator("li").inner_text()
    assert search.input_value() == "Cairo"


@pytest.mark.parametrize("browser_page", ["manager"], indirect=True, scope="function")
def test_edit_ticket(browser_page):
    """Use a fresh demo so closing Beirut cannot change another test's list."""
    page = browser_page
    resolution = "Explained how to reset the viewer."

    def open_from_list(status):
        """Follow the visible ticket link and check the saved status on both pages."""
        page.get_by_role("link", name="Tickets", exact=True).click()
        page.wait_for_url("**/tickets")
        row = page.locator("li").filter(has_text="Viewer closes by itself")
        assert row.locator(".status").inner_text() == status
        row.get_by_role("link").click()
        page.wait_for_url("**/tickets/00001001")
        assert page.locator("main .status").inner_text() == status
        assert page.get_by_role("radio", name=status).is_checked()

    open_from_list("Open")
    kind = page.get_by_role("combobox", name="Type")
    assert kind.input_value() == "Problem"
    for status in ("In progress", "Closed"):
        radio = page.get_by_role("radio", name=status)
        assert radio.is_enabled()
        radio.check()
        if status == "In progress":
            assert kind.get_by_role("option", name="Question").is_enabled()
            kind.select_option(label="Question")
        else:
            page.get_by_label("Resolution").fill(resolution)
        page.get_by_role("button", name="Save ticket").click()
        page.locator("main .status").filter(has_text=status).wait_for()
        open_from_list(status)
        assert page.locator('dt:text-is("Type") + dd').inner_text() == "Question"
        assert kind.input_value() == "Question"
    assert page.locator('dt:text-is("Resolution") + dd').inner_text() == resolution
    assert page.get_by_label("Resolution").input_value() == resolution
