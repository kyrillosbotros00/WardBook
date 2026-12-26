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

SAVED_STATUS = 'main dt:text-is("Status") + dd .status'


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
                context = browser.new_context(base_url=url, java_script_enabled=False)
                page = context.new_page()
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
    assert page.locator("tbody .status").all_inner_texts() == [
        "Closed",
        "In progress",
        "Open",
    ]
    fits(page)
    check_words(page, "td a bdi")
    check_words(page, "td:nth-child(3) bdi")
    page.get_by_label("Product").select_option("RIS")
    page.get_by_label("Zone").select_option("Zone 3")
    page.get_by_label("Status").select_option("In progress")
    page.get_by_role("button", name="Filter tickets").click()
    page.wait_for_url("**/tickets?product=RIS*")
    assert page.locator("tbody .status").all_inner_texts() == ["In progress"]
    page.get_by_role(
        "link", name="Worklist shows yesterday's patients", exact=True
    ).click()
    page.wait_for_url("**/tickets/00001002")
    assert page.locator(SAVED_STATUS).inner_text() == "In progress"
    fits(page)
    page.goto("/tickets/00001001")
    assert page.locator(SAVED_STATUS).inner_text() == "Open"
    assert page.locator("input:checked").input_value() == "Open"
    assert (
        page.locator(".lines div").first.evaluate("e => getComputedStyle(e).direction")
        == "rtl"
    )
    toggle = page.get_by_text("Chat", exact=True)
    chat = page.locator("details .lines")
    assert chat.is_visible()
    before = toggle.bounding_box()
    toggle.click()
    assert not chat.is_visible() and toggle.bounding_box() == before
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
    assert page.locator("tbody .status").all_inner_texts() == ["In progress"]
    page.go_back()
    assert page.locator("tbody .status").all_inner_texts() == [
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
    page.get_by_role("button", name="Save ticket").last.click()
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
    assert "Dubai" in page.locator("tbody tr").inner_text()
    page.go_back()
    assert page.locator("tbody tr").count() == count
    assert "Beirut" in page.locator("tbody").inner_text()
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
    assert "Cairo" in page.locator("tbody tr").inner_text()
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
        row = page.locator("tbody tr").filter(has_text="Viewer closes by itself")
        assert row.locator(".status").inner_text() == status
        row.get_by_role("link").click()
        page.wait_for_url("**/tickets/00001001")
        assert page.locator(SAVED_STATUS).inner_text() == status
        assert page.get_by_role("radio", name=status).is_checked()

    open_from_list("Open")
    kind = page.get_by_role("combobox", name="Type")
    assert kind.input_value() == "Problem"
    for status in ("In progress", "Closed"):
        radio = page.get_by_role("radio", name=status)
        assert radio.is_enabled()
        group = page.get_by_role("group", name="Status")
        assert group.get_by_role("radio").count() == 3
        for step in ("Open", "In progress", "Closed"):
            assert group.get_by_role("radio", name=step, exact=True).is_visible()
        group.locator("input:checked").focus()
        page.keyboard.press("ArrowRight")
        assert radio.is_checked()
        assert (
            group.locator("label:has(:focus-visible)").evaluate(
                "e => getComputedStyle(e).textDecorationLine"
            )
            == "underline"
        )
        assert page.locator(SAVED_STATUS).inner_text() != status
        assert (
            group.locator("label:has(input:checked)")
            .evaluate("e => getComputedStyle(e, '::before').content")
            .startswith('"● "')
        )
        done = group.locator("label:has(~ label input:checked)")
        assert done.count() == (1 if status == "In progress" else 2)
        assert done.evaluate_all("""els => els.every(e =>
            getComputedStyle(e, '::before').content.includes('✓'))""")
        if status == "In progress":
            assert kind.get_by_role("option", name="Question").is_enabled()
            kind.select_option(label="Question")
        else:
            page.get_by_label("Resolution").fill(resolution)
        buttons = page.get_by_role("button", name="Save ticket")
        assert buttons.count() == 2
        buttons.nth(0 if status == "In progress" else 1).click()
        page.locator(SAVED_STATUS).filter(has_text=status).wait_for()
        open_from_list(status)
        assert page.locator('dt:text-is("Type") + dd').inner_text() == "Question"
        assert kind.input_value() == "Question"
    assert page.locator('dt:text-is("Resolution") + dd').inner_text() == resolution
    assert page.get_by_label("Resolution").input_value() == resolution


def fields_in(area):
    """Read only values paired directly with their labels."""
    return area.locator("dt").evaluate_all(
        "labels => Object.fromEntries(labels.map(e => [e.innerText, e.nextElementSibling.innerText]))"
    )


@pytest.mark.parametrize("width", [390, 1280])
def test_record_fields(browser_page, width):
    """Compare the profile, reported version and ticket details."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto("/customers?q=Cairo")
    page.locator("main a[href^='/customers/']").last.click()
    products = page.locator(".product")
    assert sorted(
        [fields_in(item) for item in products.all()], key=lambda d: d["Product"]
    ) == [
        {"Product": "PACS", "Version": "5.0.3.1123"},
        {"Product": "RIS", "Version": "5.1.0.96"},
    ]
    for item in products.all():
        assert (
            item.locator("dd").first.bounding_box()["y"]
            < item.locator("dt").last.bounding_box()["y"]
        )
    facts = fields_in(page.locator(".key"))
    assert facts.pop("Contract end date")
    assert facts == {
        "Branch": "Cairo",
        "Country": "Egypt",
        "Zone": "Zone 2",
        "Contract status": "Active",
        "Concurrent users": "120",
    }
    page.locator(".product dd bdi").evaluate_all(
        "els => els.forEach(e => e.textContent='1'.repeat(500))"
    )
    fits(page)
    page.goto("/tickets/00001001")
    assert fields_in(page)["Version"] == "unknown"
    page.locator("main a").first.click()
    assert fields_in(page)["Version"] == "unknown"
    assert fields_in(page)["Concurrent users"] == "unknown"
    page.goto("/tickets/00001002")
    facts = fields_in(page)
    for label, expected in {
        "Customer": "Nile Crest Hospital",
        "Branch": "Dubai",
        "Country": "United Arab Emirates",
        "Contract status": "Active",
        "Product": "RIS",
        "Version": "4.1.2.310",
        "Product team": "RIS",
        "Zone": "Zone 3",
        "Name": "Dana Noor",
        "Email": "dana@nilecrest.example",
        "Language": "English",
    }.items():
        assert facts[label] == expected
    assert facts["Contract end date"]
    page.locator("dd bdi").evaluate_all(
        "els => els.forEach(e => e.textContent='W'.repeat(500))"
    )
    fits(page)


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize(
    "path, labels",
    [
        (
            "/customers",
            "Customer|Branch|Country|Zone|Contract status|Contract end date",
        ),
        ("/tickets", "Ticket number|Title|Customer|Branch|Product|Zone|Status"),
    ],
)
def test_tables(browser_page, width, path, labels):
    """Check computed accessibility roles and visible labels for every cell."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto(path)
    table = page.get_by_role("table")
    assert table.count() == 1
    tree = table.aria_snapshot()
    headings = labels.split("|")
    assert tree.count("columnheader ") == len(headings)
    assert tree.count("cell ") == len(headings) * (7 if path == "/customers" else 3)
    assert table.get_by_role("columnheader").all_text_contents() == headings
    rows = table.get_by_role("row").all()
    assert len(rows) == (8 if path == "/customers" else 4)
    for row in rows[1:]:
        cells = row.get_by_role("cell")
        assert cells.count() == len(headings)
        assert all(cells.all_inner_texts())
        if width == 390:
            assert (
                cells.evaluate_all("""els => els.map(e =>
                JSON.parse(getComputedStyle(e, '::before').content.split(" / ")[0]))""")
                == headings
            )
    page.locator("tbody bdi").evaluate_all(
        "els => els.forEach(e => e.textContent='W'.repeat(500))"
    )
    fits(page)


@pytest.mark.parametrize("browser_page", ["manager"], indirect=True, scope="function")
def test_unsaved(browser_page):
    """A refused close stays editable, a stale close shows the saved path."""
    page = browser_page
    page.goto("/tickets/00001001")
    page.get_by_text("Closed", exact=True).click()
    assert page.get_by_role("radio", name="Closed").is_checked()
    assert page.locator(SAVED_STATUS).inner_text() == "Open"
    page.get_by_role("combobox", name="Type", exact=True).select_option("Question")
    page.get_by_role("button", name="Save ticket").first.click()
    assert (
        page.get_by_role("alert").inner_text()
        == "Enter Resolution before closing the ticket."
    )
    assert page.get_by_role("radio", name="Closed").is_checked()
    assert (
        page.get_by_role("combobox", name="Type", exact=True).input_value()
        == "Question"
    )
    other = page.context.new_page()
    other.goto(page.url)
    other.get_by_role("radio", name="In progress").check()
    other.get_by_role("button", name="Save ticket").last.click()
    other.locator(SAVED_STATUS).filter(has_text="In progress").wait_for()
    other.close()
    page.get_by_label("Resolution").fill("تم")
    page.get_by_role("button", name="Save ticket").first.click()
    assert (
        page.get_by_role("alert").inner_text()
        == "This ticket changed. Review the latest ticket before saving again."
    )
    assert page.get_by_role("radio").count() == 0
    assert page.get_by_role("button", name="Save ticket").count() == 0
    assert page.locator(".path [aria-current=step]").inner_text() == "In progress"
    draft = page.locator("section").filter(has_text="Unsaved changes")
    assert fields_in(draft) == {
        "Status": "Closed",
        "Type": "Question",
        "Resolution": "تم",
    }


def test_new_customer_keeps_draft_after_back(browser_page):
    """Keep a new profile's draft when leaving and returning before saving."""
    page = browser_page
    page.goto("/customers/new")
    page.get_by_label("Customer name").fill("École سلام")
    page.get_by_label("Branch name").fill("Main")
    page.get_by_label("Country").select_option(label="Egypt")
    page.get_by_role("link", name="Tickets", exact=True).click()
    page.wait_for_url("**/tickets")
    page.go_back()
    assert page.get_by_label("Customer name").input_value() == "École سلام"
    assert page.get_by_label("Branch name").input_value() == "Main"
    assert page.get_by_label("Country").input_value() == "Egypt"


@pytest.mark.parametrize("browser_page", ["manager"], indirect=True, scope="function")
def test_back_after_another_tab_closes_ticket(browser_page):
    """Back must not silently submit an old draft over a newer resolution."""
    page = browser_page
    path = "/tickets/00001001"
    page.goto(path)
    page.get_by_role("radio", name="In progress").check()
    page.get_by_label("Resolution").fill("Unfinished draft")
    page.get_by_role("link", name="Tickets", exact=True).click()
    page.wait_for_url("**/tickets")

    other = page.context.new_page()
    other.goto(path)
    other.get_by_role("radio", name="Closed").check()
    other.get_by_label("Resolution").fill("Fixed in another tab")
    other.get_by_role("button", name="Save ticket").first.click()
    other.locator(SAVED_STATUS).filter(has_text="Closed").wait_for()
    other.close()

    page.go_back()
    page.get_by_role("button", name="Save ticket").last.click()
    page.goto(path)
    assert (page.locator(SAVED_STATUS).inner_text(), fields_in(page)["Resolution"]) == (
        "Closed",
        "Fixed in another tab",
    )


@pytest.mark.parametrize("browser_page", ["manager"], indirect=True, scope="function")
@pytest.mark.parametrize("product", [False, True], ids=["branch", "version"])
def test_back_after_another_tab_edits_profile(browser_page, product):
    """Protect a newer branch or product version from a restored draft."""
    page = browser_page
    page.goto("/customers?q=Cairo")
    profile = page.locator("tbody a").get_attribute("href")
    path = profile if product else profile + "/edit"
    draft, latest = ("7.0", "9.0") if product else ("First draft", "Other branch")

    def editor(tab):
        """Open the relevant form on either visit."""
        if product:
            card = tab.locator(".product.PACS")
            if not card.locator("details[open]").count():
                card.locator("summary").click()
            field = card.get_by_role("textbox", name="PACS version")
            return field, card.get_by_role("button", name="Save version")
        return tab.get_by_label("Branch name"), tab.get_by_text("Save customer")

    page.goto(path)
    editor(page)[0].fill(draft)
    page.get_by_role("link", name="Tickets", exact=True).click()
    page.wait_for_url("**/tickets")
    other = page.context.new_page()
    other.goto(path)
    field, save = editor(other)
    field.fill(latest)
    save.click()
    other.get_by_text(latest, exact=True).wait_for()
    other.close()

    page.go_back()
    editor(page)[1].click()
    page.goto(profile)
    if product:
        assert fields_in(page.locator(".product.PACS"))["Version"] == latest
    else:
        assert fields_in(page)["Branch"] == latest


@pytest.mark.parametrize("path", ["/customers", "/tickets"])
@pytest.mark.parametrize("width", [769, 900, 1024, 1280])
def test_long_record_keeps_short_headings_readable(browser_page, path, width):
    """One long row must not turn Zone into a vertical stack of letters."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto(path)
    page.locator("tbody tr").first.locator("bdi").evaluate_all(
        "els => els.forEach(e => e.textContent = 'W'.repeat(250))"
    )
    fits(page)
    zone = page.get_by_role("columnheader", name="Zone")
    assert (
        zone.evaluate("""e => {
        const range = document.createRange()
        range.selectNodeContents(e)
        return range.getClientRects().length
    }""")
        == 1
    )

    broken = page.locator("th, td:not(:has(bdi))").evaluate_all(r"""cells => {
        const range = document.createRange()
        const broken = []
        for (const cell of cells) {
            const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT)
            while (walker.nextNode()) {
                const node = walker.currentNode
                for (const word of node.data.matchAll(/\S+/g)) {
                    range.setStart(node, word.index)
                    range.setEnd(node, word.index + word[0].length)
                    if (range.getClientRects().length !== 1) broken.push(word[0])
                }
            }
        }
        return broken
    }""")
    assert not broken

    # Whole words can still wrap between the zone and its number or within a date.
    assert page.locator("td[data-label=Zone], td time").evaluate_all("""els =>
        els.every(e => {
            const range = document.createRange()
            range.selectNodeContents(e)
            return range.getClientRects().length === 1
        })""")


@pytest.mark.parametrize("browser_page", ["manager"], indirect=True, scope="function")
def test_product_forms_after_back(browser_page):
    """A restored add draft must not follow a changed product selection."""
    page = browser_page
    page.goto("/customers?q=Beirut")
    path = page.locator("tbody a").get_attribute("href")
    page.goto(path)
    page.locator(".card > details > summary").click()
    page.locator("select[name=Product__c]").select_option("ERP")
    page.locator(".card > details input[name=Version__c]").fill("7.0")
    page.locator("nav a").first.click()
    other = page.context.new_page()
    other.goto(path)
    other.locator(".card > details > summary").click()
    other.locator("select[name=Product__c]").select_option("ERP")
    other.locator(".card > details input[name=Version__c]").fill("9.0")
    other.locator("button[value=add]").click()
    other.locator(".product.ERP").wait_for()
    other.close()
    page.go_back()
    assert page.locator("select[name=Product__c]").input_value() == "RIS"
    assert page.locator(".card > details input[name=Version__c]").input_value() == ""
    assert fields_in(page.locator(".product.ERP"))["Version"] == "9.0"
    page.get_by_role("button", name="Remove PACS").click()
    page.locator(".product.ERP").wait_for()
    assert not page.locator(".product.PACS").count()
    assert fields_in(page.locator(".product.ERP"))["Version"] == "9.0"


def contrast(page):
    """Measure rendered text, control borders and focus against opaque backgrounds."""
    return page.evaluate(r"""() => {
        const ratios = {text: Infinity, edge: Infinity, focus: Infinity}
        function light(rgb) {
            const [r,g,b] = rgb.match(/\d+/g).map(x => x/255)
                .map(x => x <= .04045 ? x/12.92 : ((x+.055)/1.055)**2.4)
            return .2126*r + .7152*g + .0722*b + .05
        }
        function check(kind, color, element, fill) {
            while (getComputedStyle(element).backgroundColor === 'rgba(0, 0, 0, 0)')
                element = element.parentElement
            const ratio = light(color)/light(fill || getComputedStyle(element).backgroundColor)
            ratios[kind] = Math.min(ratios[kind], Math.max(ratio,1/ratio))
        }
        for (const e of document.querySelectorAll('body *')) {
            if (!e.getClientRects().length || e.closest('svg')) continue
            if (e.matches('td') && getComputedStyle(e,'::before').content !== 'none')
                check('text',getComputedStyle(e,'::before').color,e)
            const s = getComputedStyle(e)
            const step = e.matches('.path label, .path li')
            const fill = step && getComputedStyle(e, "::after").backgroundColor
            if (e.matches('input:not([type=radio]),select,textarea') ||
                Array.from(e.childNodes).some(n => n.nodeType===3 && n.data.trim()))
                check('text',s.color,e,step && fill.startsWith("rgb(") ? fill : null)
            if (e.matches('button,.btn,input:not([type=radio]),select,textarea') &&
                s.borderColor !== 'rgba(0, 0, 0, 0)')
                check('edge',s.borderColor,e.parentElement)
            if (e.matches('label:has(input:focus-visible)'))
                check('focus',s.textDecorationColor,e)
            if (e.matches('label:has(input[type=radio])'))
                check('edge',s.backgroundColor,e.parentElement)
            if (e.matches(':focus-visible') && e.type !== 'radio')
                check('focus',s.outlineColor,e.parentElement)
        }
        return ratios
    }""")


@pytest.mark.parametrize("width", [390, 1280])
def test_keyboard_and_contrast(browser_page, width):
    """Tab through each view without scripts and monitor browser policy errors."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    origin = page.evaluate("location.origin")
    problems = []

    def network(request):
        """Record outside requests."""
        if not request.url.startswith(origin + "/"):
            problems.append(request.url)

    def console(message):
        """Ignore expected HTTP status messages from error pages."""
        if message.type == "error" and "404" not in message.text:
            problems.append(message.text)

    def failed(request):
        """Capture blocked resources as well as console errors."""
        problems.append(request.failure)

    page.on("requestfailed", failed)
    page.on("request", network)
    page.on("console", console)
    page.goto("/customers?q=Dubai")
    profile = page.locator("main a[href^='/customers/']").last.get_attribute("href")
    for path in (
        "/sign-in",
        "/customers",
        "/customers/new",
        profile,
        profile + "/edit",
        "/tickets",
        "/tickets/00001001",
        "/tickets/00001002",
        "/tickets/00001003",
        "/tickets/missing",
        "/customers?q=absent",
        "/tickets?product=ERP&zone=Zone+2",
    ):
        page.goto(path)
        assert page.title() and page.locator("h1").count() == 1
        assert page.locator(".band svg").count() == 1
        assert not page.locator("script,[style]").count()
        assert page.locator("input:not([type=hidden]),select,textarea").evaluate_all(
            "els => els.every(e => e.labels.length)"
        )
        for toggle in page.locator("summary").all():
            toggle.focus()
            if toggle.evaluate("e => e.parentElement.open"):
                page.keyboard.press("Enter")
                assert not toggle.evaluate("e => e.parentElement.open")
            page.keyboard.press("Enter")
            assert toggle.evaluate("e => e.parentElement.open")
        fits(page)
        check_focus(page, path)
    page.remove_listener("requestfailed", failed)
    page.remove_listener("request", network)
    page.remove_listener("console", console)
    assert not problems


def check_focus(page, path):
    """Start with a reverse tab to the first control, then follow the tab order."""
    controls = page.locator(
        "a,button,input:not([type=hidden]):not([type=radio]),input:checked,select,textarea,summary"
    )
    controls.nth(1).focus()
    for index in range(controls.count()):
        page.keyboard.press("Tab" if index else "Shift+Tab")
        assert controls.nth(index).evaluate("""e => e.matches(':focus-visible') &&
            (e.type === 'radio' ? getComputedStyle(e.parentElement).textDecorationLine === 'underline'
            : parseFloat(getComputedStyle(e).outlineWidth) >= 2)"""), path
        ratios = contrast(page)
        assert ratios["text"] >= 4.5
        assert ratios["edge"] >= 3 and ratios["focus"] >= 3


@pytest.mark.parametrize("width", [390, 1280])
def test_chat_alignment(browser_page, width):
    """Each bubble starts on its own reading side, even in a mixed chat."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto("/tickets/00001001")
    chat = page.locator(".chat .lines")
    assert chat.is_visible()
    arabic, english, more = chat.locator("div").all()
    english.evaluate("e => e.textContent = 'Hello'")
    area = chat.bounding_box()
    assert english.bounding_box()["x"] == area["x"]
    for line in (arabic, more):
        box = line.bounding_box()
        assert box["x"] + box["width"] == area["x"] + area["width"]


@pytest.mark.parametrize("width", [390, 1280])
@pytest.mark.parametrize("path", ["/tickets", "/customers"])
def test_table_corners(browser_page, width, path):
    """Round only the painted surfaces and allow focus to extend past them."""
    page = browser_page
    page.set_viewport_size({"width": width, "height": 960})
    page.goto(path)
    table = page.locator("table")
    last = table.locator("tbody tr").last
    last.hover()
    assert table.evaluate("""e => [e,e.closest('.card')].every(el =>
        getComputedStyle(el).overflow === 'visible')""")
    for side, child in (("Left", "first"), ("Right", "last")):
        surface = last if width == 390 else last.locator(f"td:{child}-child")
        assert surface.evaluate(
            """(e,side) => {
            const s = getComputedStyle(e)
            return s.backgroundColor !== 'rgba(0, 0, 0, 0)' &&
                parseFloat(s['borderBottom'+side+'Radius']) > 0
        }""",
            side,
        )
    if width == 1280:
        table.evaluate("e => e.parentElement.prepend(e)")
        for side, child in (("Left", "first"), ("Right", "last")):
            assert table.locator(f"th:{child}-child").evaluate(
                "(e,side) => parseFloat(getComputedStyle(e)['borderTop'+side+'Radius']) > 0",
                side,
            )
