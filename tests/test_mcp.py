"""Exercise Streamable HTTP against a private server or a running demo."""

import asyncio
import json
import os
import secrets
import socket
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from threading import Thread
from uuid import uuid4

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from wardbook.access import new_token
from wardbook.setup import load_demo
from wardbook.web import create_app

PATH = "/platform/mcp/v1/platform/sobject-mutations"
QUERY = "soqlQuery"
CREATE = "createSobjectRecord"
EXTERNAL = os.getenv("WARDBOOK_URL")
pytestmark = pytest.mark.anyio


@dataclass
class Demo:
    """Keep credentials out of test reports."""

    url: str
    token: str = field(repr=False)
    password: str = field(repr=False)
    sessions: object = field(default=None, repr=False)

    @asynccontextmanager
    async def connect(self, **headers):
        """Initialize the SDK over a fresh authenticated connection."""
        headers.setdefault("Authorization", f"Bearer {self.token}")
        async with (
            asyncio.timeout(30),
            httpx2.AsyncClient(headers=headers, timeout=10) as http,
            Client(streamable_http_client(self.url + PATH, http_client=http)) as client,
        ):
            yield client


@pytest.fixture
def anyio_backend():
    """Use the same event loop as the server."""
    return "asyncio"


@pytest.fixture(scope="module")
def demo(tmp_path_factory, request):
    """Bind before starting the thread and always shut it down."""
    if EXTERNAL:
        yield Demo(
            EXTERNAL.rstrip("/").removesuffix(PATH),
            os.environ["WARDBOOK_TOKEN"],
            os.environ["WARDBOOK_PASSWORD"],
        )
        return
    folder = tmp_path_factory.mktemp("mcp")
    with pytest.MonkeyPatch.context() as env, socket.socket() as sock:
        env.setenv("WARDBOOK_DATA", str(folder))
        if hasattr(request, "param"):
            env.setenv("WARDBOOK_HOSTS", request.param)
        else:
            env.delenv("WARDBOOK_HOSTS", raising=False)
        app = create_app(folder)
        password = secrets.token_urlsafe()
        with app.state.sessions.begin() as db:
            load_demo(db, password)
            token = new_token(db, "agents")
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None))
        thread = Thread(target=server.run, args=([sock],), daemon=True)
        thread.start()
        try:
            yield Demo(
                f"http://127.0.0.1:{sock.getsockname()[1]}",
                token,
                password,
                app.state.sessions,
            )
        finally:
            server.should_exit = True
            thread.join(15)
            assert not thread.is_alive()


def success(result):
    """Check the machine and text representations agree."""
    assert not result.is_error
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content


def failure(result, code, fields):
    """Require exactly one Salesforce error with no successful payload."""
    assert result.is_error and result.structured_content is None
    (block,) = result.content
    (error,) = json.loads(block.text)
    assert set(error) == {"errorCode", "message", "fields"}
    assert error["errorCode"] == code and error["fields"] == fields
    assert error["message"].strip()
    return error["message"]


async def read(client, query):
    """Require the complete REST envelope."""
    data = success(await client.call_tool(QUERY, {"query": query}))
    rows = data["records"]
    assert data == {"totalSize": len(rows), "done": True, "records": rows}
    assert data["done"] is True
    return rows


async def cairo_id(client):
    """Look up the demo branch before creating tickets."""
    (branch,) = await read(
        client,
        "SELECT Id FROM Account WHERE Name='Nile Crest Hospital' AND Site='Cairo'",
    )
    return branch["Id"]


async def ticket(client, **values):
    """Build an independent retry group for the Cairo branch."""
    return case_args(await cairo_id(client), **values)


def case_args(account_id, **values):
    """Give each ticket its own subject and retry key."""
    key = uuid4().hex
    body = {
        "AccountId": account_id,
        "Product__c": "PACS",
        "Subject": f"Demo {key}",
        "EscalationKey__c": key,
    }
    return {"sobject-name": "Case", "body": body | values}


async def saved(client, args, result):
    """Match the returned id to exactly one stored ticket by key."""
    data = success(result)
    assert data == {"id": data["id"], "success": True, "errors": []}
    assert data["success"] is True and len(data["id"]) == 18
    body = args["body"]
    (row,) = await read(
        client,
        "SELECT Id,CaseNumber,AccountId,Subject,Product__c,Status "
        f"FROM Case WHERE EscalationKey__c='{body['EscalationKey__c']}'",
    )
    assert row["Id"] == data["id"]
    assert row["Status"] == "Open"
    for name in ("AccountId", "Product__c", "Subject"):
        assert row[name] == body[name]
    assert row["CaseNumber"].isdigit()
    return row["CaseNumber"]


async def test_tools(demo):
    """Advertise only the two exact public signatures."""
    async with demo.connect() as client:
        caps = client.server_capabilities
        assert caps.resources is caps.prompts is None
        listing = await client.list_tools()
        assert not listing.next_cursor and len(listing.tools) == 2
        expected = {
            QUERY: {"query": "string"},
            CREATE: {"sobject-name": "string", "body": "object"},
        }
        for tool in listing.tools:
            assert tool.description
            schema = tool.input_schema
            assert schema["type"] == "object"
            assert schema["additionalProperties"] is False
            fields = expected.pop(tool.name)
            assert set(schema["required"]) == fields.keys()
            assert {k: v["type"] for k, v in schema["properties"].items()} == fields
        assert not expected


async def test_demo_reads(demo):
    """Check all demo branches and only Cairo's installed versions."""
    async with demo.connect() as client:
        rows = await read(client, "SELECT Name, Site FROM Account")
        assert len(rows) == len({(r["Name"], r["Site"]) for r in rows})
        assert {(r["Name"], r["Site"]) for r in rows} >= {
            ("Acacia Plains Hospital", "Main"),
            ("Cedarfall General", "Main"),
            ("Clinique Beaulac", "Main"),
            ("Harborlight Clinic", "Beirut"),
            ("Nile Crest Hospital", "Cairo"),
            ("Nile Crest Hospital", "Dubai"),
            ("Old Quay Radiology", "Perth"),
        }
        rows = await read(
            client,
            "SELECT Product__c,Version__c FROM Asset WHERE "
            "Account.Name='Nile Crest Hospital' AND Account.Site='Cairo'",
        )
        assert sorted((r["Product__c"], r["Version__c"]) for r in rows) == [
            ("PACS", "5.0.3.1123"),
            ("RIS", "5.1.0.96"),
        ]


@asynccontextmanager
async def bounded_http(**options):
    """Limit total time even when the server keeps sending small chunks."""
    async with asyncio.timeout(30), httpx2.AsyncClient(**options) as http:
        yield http


async def login(http, demo, username):
    """Require an actual authenticated team page."""
    response = await http.post(
        "/sign-in",
        headers={"Origin": demo.url},
        data={"username": username, "password": demo.password},
    )
    assert response.status_code == 303
    page = await http.get("/tickets")
    assert page.status_code == 200 and "<h1>Your team</h1>" in page.text
    assert f"<dt>Product team</dt><dd>{username[:-1].upper()}</dd>" in page.text
    assert f"<dt>Zone</dt><dd>Zone {username[-1]}</dd>" in page.text
    return page.text


async def test_open_and_route(demo):
    """Verify both team views after a committed create."""
    async with demo.connect() as client:
        args = await ticket(client)
        number = await saved(client, args, await client.call_tool(CREATE, args))
    for user, visible in [("pacs2", True), ("ris3", False)]:
        async with bounded_http(base_url=demo.url, timeout=10) as http:
            page = await login(http, demo, user)
            assert (f'href="/tickets/{number}"' in page) is visible
            assert (args["body"]["Subject"] in page) is visible


@pytest.mark.parametrize("parallel", [False, True])
async def test_duplicate(demo, parallel):
    """Check two sequential retries and a race with one winner."""
    async with demo.connect() as client:
        args = await ticket(client)
        if parallel:
            calls = await asyncio.gather(
                *(client.call_tool(CREATE, args) for _ in range(2))
            )
            first, retry = sorted(calls, key=lambda r: r.is_error)
            retries = [retry]
        else:
            first = await client.call_tool(CREATE, args)
            retries = [await client.call_tool(CREATE, args) for _ in range(2)]
        for retry in retries:
            failure(retry, "DUPLICATE_VALUE", ["EscalationKey__c"])
        await saved(client, args, first)
        (only,) = await read(
            client, f"SELECT Id FROM Case WHERE Subject='{args['body']['Subject']}'"
        )
        assert only["Id"] == first.structured_content["id"]


async def test_permissions(demo, fields):
    """Refuse complete accounts and staff-only fields without saving either record."""
    account = fields | {
        "Name": f"Demo {uuid4().hex}",
        "ContractEndDate__c": fields["ContractEndDate__c"].isoformat(),
    }
    async with demo.connect() as client:
        args = await ticket(client, Status="Closed")
        for values, name in [
            ({"sobject-name": "Account", "body": account}, "sobject-name"),
            (args, "Status"),
        ]:
            failure(
                await client.call_tool(CREATE, values),
                "INSUFFICIENT_ACCESS_OR_READONLY",
                [name],
            )
        assert not await read(
            client, f"SELECT Id FROM Account WHERE Name='{account['Name']}'"
        )
        key = args["body"]["EscalationKey__c"]
        assert not await read(
            client, f"SELECT Id FROM Case WHERE Subject='{args['body']['Subject']}'"
        )
        assert not await read(
            client, f"SELECT Id FROM Case WHERE EscalationKey__c='{key}'"
        )


async def test_bearer(demo):
    """Reject missing, incorrect, malformed and repeated credentials."""
    good = ("Authorization", f"Bearer {demo.token}")
    async with bounded_http(base_url=demo.url) as http:
        for headers in [
            [],
            [("Authorization", f"Bearer {secrets.token_urlsafe(32)}")],
            [("Authorization", f"Basic {demo.token}")],
            [good, good],
        ]:
            assert (await http.get(PATH, headers=headers)).status_code == 401
            for method in ("initialize", "tools/list", "tools/call"):
                r = await http.post(
                    PATH,
                    headers=headers,
                    json={"jsonrpc": "2.0", "id": 1, "method": method},
                )
                assert (
                    r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
                )


async def test_hosts(demo):
    """Accept the container address and reject foreign hosts and origins."""
    defaults = ["localhost", "127.0.0.1", "wardbook"]
    configured = EXTERNAL and os.getenv("WARDBOOK_HOSTS")
    names = [h.strip() for h in configured.split(",")] if configured else defaults
    primary = f"{names[-1]}:8001"
    async with demo.connect(Host=primary) as client:
        assert len((await client.list_tools()).tools) == 2
    for host in [*names, *(f"{h}:4321" for h in names)]:
        async with demo.connect(Host=host, Origin=f"http://{host}") as client:
            assert len((await client.list_tools()).tools) == 2
    async with bounded_http(
        base_url=demo.url, headers={"Authorization": f"Bearer {demo.token}"}
    ) as http:
        for host in set(defaults) - set(names):
            response = await http.post(PATH, headers={"Host": host}, json={})
            assert response.status_code == 421
        if names[0] != names[-1]:
            headers = {"Host": primary, "Origin": f"http://{names[0]}:8001"}
            assert (await http.post(PATH, headers=headers, json={})).status_code == 403
        for headers, status in [
            ({"Host": "other.example"}, 421),
            ({"Host": "other.example.test"}, 421),
            ({"Host": f"{names[-1]}:*"}, 421),
            ({"Origin": "https://other.example"}, 403),
            ({"Host": primary, "Origin": f"http://{names[0]}:8002"}, 403),
        ]:
            assert (
                await http.post(PATH, headers=headers, json={})
            ).status_code == status


async def test_exact_path_and_separate_credentials(demo):
    """Keep cookies, tokens and form protections on their own side."""
    async with bounded_http(base_url=demo.url) as http:
        await login(http, demo, "pacs2")
        assert (await http.post(PATH, json={})).status_code == 401
    async with bounded_http(
        base_url=demo.url, headers={"Authorization": f"Bearer {demo.token}"}
    ) as http:
        for path in (
            "/tickets",
            PATH + "/",
            PATH + "x",
            PATH + "/tools",
            PATH.upper(),
            PATH.replace("platform", "%70latform"),
        ):
            response = await http.get(path)
            assert (
                response.status_code == 303
                and response.headers["location"] == "/sign-in"
            )
            assert (await http.post(path)).status_code == 403
        r = await http.post(
            "/customers/new", headers={"Origin": demo.url}, data={"Name": "Demo"}
        )
        assert r.status_code == 303 and r.headers["location"] == "/sign-in"


local = pytest.mark.skipif(
    bool(EXTERNAL), reason="Requires access to the running server internals"
)


@local
@pytest.mark.parametrize(
    "hosts",
    [
        "",
        " , ",
        "localhost,",
        "*",
        "https://localhost",
        "wardbook:8001",
        "bad name",
        "-bad",
        "a..b",
    ],
)
def test_invalid_hosts(tmp_path, monkeypatch, hosts):
    """Refuse unsafe configuration at startup."""
    monkeypatch.setenv("WARDBOOK_HOSTS", hosts)
    with pytest.raises(ValueError, match="WARDBOOK_HOSTS"):
        create_app(tmp_path)


@local
async def test_rotation(demo):
    """Recheck even an initialized connection before a list or a call."""
    with demo.sessions.begin() as db:
        old = new_token(db, "live-chat")
    async with demo.connect(Authorization=f"Bearer {old}") as client:
        assert len((await client.list_tools()).tools) == 2
        with demo.sessions.begin() as db:
            fresh = new_token(db, "live-chat")
        async with bounded_http(
            base_url=demo.url, headers={"Authorization": f"Bearer {old}"}
        ) as http:
            for method in ("tools/list", "tools/call"):
                r = await http.post(
                    PATH, json={"jsonrpc": "2.0", "id": 2, "method": method}
                )
                assert r.status_code == 401
        async with demo.connect(Authorization=f"Bearer {fresh}") as replacement:
            assert await read(replacement, "SELECT Id FROM Account LIMIT 1")


@pytest.mark.parametrize(
    "tool,args,code,fields",
    [
        (QUERY, {"query": 42}, "MALFORMED_QUERY", []),
        (QUERY, {"query": "DELETE FROM Account"}, "MALFORMED_QUERY", []),
        (
            QUERY,
            {"query": "SELECT Id FROM Account", "extra": True},
            "INVALID_FIELD",
            ["extra"],
        ),
        (CREATE, {"sobject-name": "Case"}, "REQUIRED_FIELD_MISSING", ["body"]),
        (CREATE, {"body": {}}, "REQUIRED_FIELD_MISSING", ["sobject-name"]),
        (CREATE, {"sobject-name": "Case", "body": []}, "INVALID_FIELD", ["body"]),
        (
            CREATE,
            {"sobject-name": "Unknown", "body": {}},
            "INSUFFICIENT_ACCESS_OR_READONLY",
            ["sobject-name"],
        ),
        (
            CREATE,
            {"sobject-name": "Case", "body": {}},
            "REQUIRED_FIELD_MISSING",
            ["AccountId"],
        ),
    ],
)
async def test_input_errors(demo, tool, args, code, fields):
    """Keep argument and record failures in the same format."""
    async with demo.connect() as client:
        failure(await client.call_tool(tool, args), code, fields)


@local
async def test_auth_database_failure(demo, monkeypatch):
    """Fail closed before parsing any request."""
    from sqlalchemy.exc import SQLAlchemyError

    def unavailable(*args):
        raise SQLAlchemyError()

    monkeypatch.setattr("wardbook.mcp_server.check_token", unavailable)
    async with bounded_http(base_url=demo.url) as http:
        response = await http.post(
            PATH, headers={"Authorization": f"Bearer {demo.token}"}
        )
        assert response.status_code == 503 and not response.content


@local
async def test_private_failure(demo, monkeypatch, caplog):
    """Even debug logging must keep submitted values and exceptions private."""
    import logging

    marker = uuid4().hex

    def locked(session, query):
        raise RuntimeError(query)

    caplog.set_level(logging.DEBUG)
    async with demo.connect() as client:
        args = await ticket(
            client, Subject=marker, SuppliedName=marker, Transcript__c=marker
        )
        success(await client.call_tool(CREATE, args))
        monkeypatch.setattr("wardbook.mcp_server.run_query", locked)
        result = await client.call_tool(
            QUERY, {"query": f"SELECT Id FROM Case WHERE Subject='{marker}'"}
        )
        message = failure(result, "UNKNOWN_EXCEPTION", [])
        assert marker not in message and "RuntimeError" not in message
    log = caplog.text
    assert "RuntimeError" in log and "test_mcp.py:" in log and "locked" in log
    if marker in log or demo.token in log:
        pytest.fail("Submitted data reached a log")


@pytest.mark.parametrize(
    "name,size",
    [
        ("AccountId", 18),
        ("SuppliedName", 80),
        ("SuppliedEmail", 80),
        ("Subject", 255),
        ("Description", 32000),
        ("Transcript__c", 131072),
        ("ProductVersion__c", 255),
        ("Language__c", 255),
        ("EscalationKey__c", 255),
        ("EscalationReason__c", 255),
    ],
)
async def test_field_limit(demo, name, size):
    """Reject each oversized field by name before any further validation."""
    async with demo.connect() as client:
        args = await ticket(client, **{name: "x" * (size + 1)})
        message = failure(await client.call_tool(CREATE, args), "INVALID_FIELD", [name])
        assert name in message and str(size) in message


@pytest.mark.parametrize(
    "name,value,choices",
    [
        ("Type", "Complaint", "Question, Problem"),
        ("OriginalType__c", "Complaint", "Question, Problem"),
        ("Product__c", "PACS5", "PACS, RIS, ERP"),
    ],
)
async def test_invalid_choice(demo, name, value, choices):
    """List valid choices even when the input is longer than any of them."""
    async with demo.connect() as client:
        args = await ticket(client, **{name: value})
        message = failure(await client.call_tool(CREATE, args), "INVALID_FIELD", [name])
        assert message == f"Choose one of these for {name}: {choices}."


async def test_long_chat(demo):
    """Count CRLF once, count lone CR, and round-trip the full Arabic text."""
    async with demo.connect() as client:
        chat = ("س\r\n" * 1999).ljust(131072, "ش")
        args = await ticket(client, Transcript__c=chat, Subject="é" * 255)
        number = await saved(client, args, await client.call_tool(CREATE, args))
        (row,) = await read(
            client, f"SELECT Transcript__c FROM Case WHERE CaseNumber='{number}'"
        )
        assert row["Transcript__c"] == chat
        for sep in ("\r", "\n", "\r\n"):
            args = await ticket(client, Transcript__c=("x" + sep) * 2000)
            message = failure(
                await client.call_tool(CREATE, args), "INVALID_FIELD", ["Transcript__c"]
            )
            assert "2000" in message and "Transcript__c" in message


async def test_request_limit(demo):
    """Bound declared and streamed bodies only after authentication."""
    data = b"x" * (2 * 1024 * 1024 + 1)

    async def chunks():
        yield data[:-1]
        yield data[-1:]

    async with bounded_http(base_url=demo.url, timeout=10) as http:
        assert (await http.post(PATH, content=data)).status_code == 401
        for content in (data, chunks()):
            response = await http.post(
                PATH,
                content=content,
                headers={
                    "Authorization": f"Bearer {demo.token}",
                    "Content-Type": "application/json",
                },
            )
            assert response.status_code == 413


@local
@pytest.mark.parametrize(
    "column,count", [("Transcript__c", 4), ("Id", 2001)], ids=["bytes", "rows"]
)
async def test_query_limits(demo, column, count):
    """Exceed only one limit and verify that one fewer record fits."""
    from wardbook.records import create_case

    async with demo.connect() as client:
        args = await ticket(client)
    body = args["body"]
    del body["EscalationKey__c"]
    if column == "Transcript__c":
        # Each ش uses two UTF-8 bytes, so four chats fill 1 MiB before JSON.
        body[column] = "ش" * 131_072
    with demo.sessions.begin() as db:
        for _ in range(count):
            create_case(db, body)
    async with demo.connect() as client:
        query = f"SELECT {column} FROM Case WHERE Subject='{body['Subject']}'"
        result = await client.call_tool(QUERY, {"query": query})
        message = failure(result, "MALFORMED_QUERY", [])
        assert "LIMIT" in message and "conditions" in message
        assert len(await read(client, query + f" LIMIT {count - 1}")) == count - 1


@local
async def test_no_body_before_auth(demo):
    """The server must reply without requesting the body from the sender."""
    async with asyncio.timeout(10):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", int(demo.url.rsplit(":", 1)[1])
        )
        try:
            writer.write(
                f"POST {PATH} HTTP/1.1\r\nHost: localhost\r\n"
                "Content-Length: 100\r\nExpect: 100-continue\r\n\r\n".encode()
            )
            await writer.drain()
            assert (await reader.readline()).startswith(b"HTTP/1.1 401 ")
        finally:
            writer.close()
            await writer.wait_closed()


async def test_stateless(demo):
    """Even a legacy handshake needs no server-side session."""
    async with bounded_http(
        base_url=demo.url,
        headers={
            "Authorization": f"Bearer {demo.token}",
            "Accept": "application/json, text/event-stream",
        },
    ) as http:
        response = await http.post(
            PATH,
            json={
                "jsonrpc": "2.0",
                "method": "initialize",
                "id": 1,
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "demo", "version": "1"},
                },
            },
        )
        assert response.status_code == 200 and "result" in response.json()
        assert "mcp-session-id" not in response.headers


async def test_legacy_client(demo):
    """Use the handshake protocol through a complete create and read."""
    async with (
        asyncio.timeout(30),
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {demo.token}"}) as http,
        Client(
            streamable_http_client(demo.url + PATH, http_client=http), mode="legacy"
        ) as client,
    ):
        assert client.protocol_version == "2025-11-25"
        args = await ticket(client)
        await saved(client, args, await client.call_tool(CREATE, args))


@local
async def test_database_workers(demo, monkeypatch):
    """Hold all worker permits, then serve a staff request while another call queues."""
    from threading import Event

    from wardbook import mcp_server

    execute = mcp_server.Endpoint.execute

    def check_capacity(endpoint, name, args):
        """Check the capacity even when the fifth request arrives late."""
        assert endpoint.slots.total_tokens == 4
        return execute(endpoint, name, args)

    monkeypatch.setattr(mcp_server.Endpoint, "execute", check_capacity)
    original = mcp_server.run_query
    entered = asyncio.Queue()
    loop = asyncio.get_running_loop()
    release = Event()

    def hold(db, query):
        """Signal arrival from the worker without timing the request."""
        loop.call_soon_threadsafe(entered.put_nowait, None)
        assert release.wait(20)
        return original(db, query)

    monkeypatch.setattr(mcp_server, "run_query", hold)
    async with demo.connect() as client, httpx2.AsyncClient(base_url=demo.url) as http:
        tasks = [
            asyncio.create_task(read(client, "SELECT Id FROM Account LIMIT 1"))
            for _ in range(5)
        ]
        try:
            async with asyncio.timeout(10):
                for _ in range(4):
                    await entered.get()
                assert (await http.get("/sign-in")).status_code == 200
                assert entered.empty()
        finally:
            release.set()
            assert all(await asyncio.gather(*tasks))


@local
@pytest.mark.parametrize("demo", ["service.example, internal"], indirect=True)
async def test_custom_hosts(demo):
    """A configured list replaces all three defaults."""
    for host in ("service.example:1234", "internal"):
        async with demo.connect(Host=host) as client:
            assert len((await client.list_tools()).tools) == 2
    async with bounded_http(
        base_url=demo.url, headers={"Authorization": f"Bearer {demo.token}"}
    ) as http:
        for host in ("localhost", "127.0.0.1", "wardbook:8001"):
            assert (
                await http.post(PATH, headers={"Host": host}, json={})
            ).status_code == 421


@pytest.mark.parametrize(
    "name,value,hint,example",
    [
        ("Name", "123", "text in quotes", "'Cairo'"),
        ("ContractEndDate__c", "'2030-02-01'", "date without quotes", "2030-02-01"),
        (
            "CreatedDate",
            "'2030-02-01T12:00:00Z'",
            "time without quotes",
            "2030-02-01T12:00:00Z",
        ),
        ("ContractActive__c", "'true'", "true or false without quotes", "true"),
    ],
)
async def test_value_help(demo, name, value, hint, example):
    """Give a usable example for each SOQL literal type."""
    async with demo.connect() as client:
        query = f"SELECT Id FROM Account WHERE {name}={value}"
        message = failure(
            await client.call_tool(QUERY, {"query": query}), "INVALID_FIELD", [name]
        )
        assert hint in message and example in message
        await read(client, f"SELECT Id FROM Account WHERE {name}={example}")


@pytest.mark.parametrize("extra", [False, True])
async def test_error_name(demo, extra):
    """Keep reflected field and argument names small."""
    async with demo.connect() as client:
        args = await ticket(client)
        name = "x" * (1024 * 1024)
        (args if extra else args["body"])[name] = "value"
        result = await client.call_tool(CREATE, args)
        assert len(result.content[0].text) < 512
        failure(result, "INVALID_FIELD", [name[:60]])


@pytest.mark.parametrize("kind", ["foreign", "repeated", "host"])
async def test_headers_before_token(demo, kind):
    """Reject invalid routing headers even with missing or wrong credentials."""
    headers = {
        "foreign": [("Origin", "https://other.example")],
        "repeated": [("Origin", demo.url)] * 2,
        "host": [("Host", "other.example")],
    }[kind]
    async with bounded_http(base_url=demo.url) as http:
        for auth in [[], [("Authorization", f"Bearer {secrets.token_urlsafe()}")]]:
            response = await http.post(PATH, headers=headers + auth, json={})
            assert response.status_code == (421 if kind == "host" else 403)


async def test_description_lines(demo):
    """Count line endings just like the transcript and the ticket page."""
    async with demo.connect() as client:
        lines = "x\r\n" * 1999
        text = lines.ljust(32000, "ش")
        args = await ticket(client, Description=text)
        number = await saved(client, args, await client.call_tool(CREATE, args))
        (row,) = await read(
            client, f"SELECT Description FROM Case WHERE CaseNumber='{number}'"
        )
        assert row["Description"] == text
        for sep in ("\r", "\n", "\r\n"):
            args = await ticket(client, Description=lines + "x" + sep)
            message = failure(
                await client.call_tool(CREATE, args), "INVALID_FIELD", ["Description"]
            )
            assert "2000" in message and "Description" in message


async def test_forty_clients(demo):
    """Create and verify forty distinct tickets concurrently without retries."""
    async with demo.connect() as client:
        account_id = await cairo_id(client)

    async def submit():
        """Use a fresh SDK connection for each independent ticket."""
        args = case_args(account_id)
        async with demo.connect() as client:
            result = await client.call_tool(CREATE, args)
            return await saved(client, args, result)

    async with asyncio.timeout(45):
        results = await asyncio.gather(
            *(submit() for _ in range(40)), return_exceptions=True
        )
    numbers = [number for number in results if isinstance(number, str)]
    assert len(numbers) == 40
    assert len(set(numbers)) == 40


@local
async def test_request_capacity(demo):
    """Hold uploads before their bodies, disconnect one and reuse its slot."""
    writers = []
    async with asyncio.timeout(20), bounded_http(base_url=demo.url) as http:
        try:
            for _ in range(64):
                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", int(demo.url.rsplit(":", 1)[1])
                )
                writers.append(writer)
                writer.write(
                    (
                        f"POST {PATH} HTTP/1.1\r\nHost: localhost\r\n"
                        f"Authorization: Bearer {demo.token}\r\n"
                        "Content-Length: 100\r\nExpect: 100-continue\r\n\r\n"
                    ).encode()
                )
                await writer.drain()
                assert (await reader.readline()).startswith(b"HTTP/1.1 100 ")
            assert (await http.get("/sign-in")).status_code == 200
            response = await http.post(PATH)
            assert (
                response.status_code == 503 and int(response.headers["retry-after"]) > 0
            )
            writers.pop().close()
            while (response := await http.post(PATH)).status_code == 503:
                await asyncio.sleep(0)
            assert response.status_code == 401
            assert (await http.post(PATH)).status_code == 401
        finally:
            for writer in writers:
                writer.close()
        async with demo.connect() as client:
            assert len((await client.list_tools()).tools) == 2


@local
async def test_disconnect_during_create(demo, monkeypatch):
    """The SDK notices a closed connection while the worker finishes its transaction."""
    from threading import Event

    from wardbook import mcp_server

    async with demo.connect() as client:
        args = await ticket(client)
    loop = asyncio.get_running_loop()
    saving = asyncio.Event()
    finished = asyncio.Event()
    disconnected = Event()
    create = mcp_server.create_case
    dispatch = mcp_server.Dispatch.__call__

    def pause_before_commit(db, body):
        case = create(db, body)
        loop.call_soon_threadsafe(saving.set)
        disconnected.wait(10)
        return case

    async def observe(self, scope, receive, send):
        async def watch():
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected.set()
            return message

        try:
            await dispatch(self, scope, watch, send)
        finally:
            loop.call_soon_threadsafe(finished.set)

    version = "2026-07-28"
    meta = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientInfo": {"name": "demo", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    data = json.dumps(
        {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 1,
            "params": {"_meta": meta, "name": CREATE, "arguments": args},
        }
    ).encode()
    async with asyncio.timeout(20):
        with monkeypatch.context() as patch:
            patch.setattr(mcp_server, "create_case", pause_before_commit)
            patch.setattr(mcp_server.Dispatch, "__call__", observe)
            _, writer = await asyncio.open_connection(
                "127.0.0.1", int(demo.url.rsplit(":", 1)[1])
            )
            try:
                writer.write(
                    (
                        f"POST {PATH} HTTP/1.1\r\nHost: localhost\r\n"
                        f"Authorization: Bearer {demo.token}\r\nMcp-Protocol-Version: {version}\r\n"
                        f"Mcp-Method: tools/call\r\nMcp-Name: {CREATE}\r\n"
                        "Content-Type: application/json\r\nAccept: application/json\r\n"
                        f"Content-Length: {len(data)}\r\n\r\n"
                    ).encode()
                    + data
                )
                await writer.drain()
                await saving.wait()
            finally:
                writer.close()
                await writer.wait_closed()
            await finished.wait()
            assert disconnected.is_set()
        async with demo.connect() as client:
            failure(
                await client.call_tool(CREATE, args),
                "DUPLICATE_VALUE",
                ["EscalationKey__c"],
            )
            key = args["body"]["EscalationKey__c"]
            (row,) = await read(
                client,
                f"SELECT Subject,Status FROM Case WHERE EscalationKey__c='{key}'",
            )
            assert row["Subject"] == args["body"]["Subject"] and row["Status"] == "Open"


@pytest.mark.parametrize("literal", ['"Cairo"', "'O'Neil'", "'St John's Hospital'"])
async def test_text_quotes(demo, literal):
    """Show how to delimit text and escape an apostrophe."""
    async with demo.connect() as client:
        query = f"SELECT Id FROM Account WHERE Name={literal}"
        result = await client.call_tool(QUERY, {"query": query})
        message = failure(result, "MALFORMED_QUERY", [])
        assert "single quotes" in message and r"'O\'Neil'" in message
        await read(client, r"SELECT Id FROM Account WHERE Name='O\'Neil'")


async def test_or_after_quote(demo):
    """Name the unsupported operator even without a separating space."""
    async with demo.connect() as client:
        query = "SELECT Id FROM Account WHERE Name='A'OR Site='B'"
        result = await client.call_tool(QUERY, {"query": query})
        message = failure(result, "MALFORMED_QUERY", [])
        assert "OR" in message


@asynccontextmanager
async def unfinished_upload(port, token):
    """Wait for the server to authenticate and start reading the body."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(
            (
                f"POST {PATH} HTTP/1.1\r\nHost: localhost\r\n"
                f"Authorization: Bearer {token}\r\n"
                "Content-Length: 10000\r\nExpect: 100-continue\r\n\r\n"
            ).encode()
        )
        await writer.drain()
        assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 100 ")
        yield reader, writer
    finally:
        writer.close()
        await writer.wait_closed()


@local
async def test_upload_deadline(demo, monkeypatch):
    """An ongoing upload expires even with fresh chunks and releases its slot."""
    from wardbook import mcp_server

    monkeypatch.setattr(mcp_server, "UPLOAD_SECONDS", 0.5)
    monkeypatch.setattr(mcp_server, "MAX_REQUESTS", 1)
    port = int(demo.url.rsplit(":", 1)[1])
    async with (
        asyncio.timeout(5),
        bounded_http(base_url=demo.url) as http,
        unfinished_upload(port, demo.token) as (reader, writer),
    ):

        async def trickle():
            while True:
                writer.write(b"x")
                await writer.drain()
                await asyncio.sleep(0.05)

        async with asyncio.TaskGroup() as group:
            sending = group.create_task(trickle())
            assert (await reader.readline()).startswith(b"HTTP/1.1 408 ")
            sending.cancel()
        assert (await http.post(PATH)).status_code == 401


@local
async def test_upload_deadline_ends_before_save(demo, monkeypatch):
    """Work after the final body chunk may outlast the upload budget."""
    from time import sleep

    from wardbook import mcp_server

    create = mcp_server.create_case

    def slow_save(db, body):
        case = create(db, body)
        sleep(0.5)
        return case

    monkeypatch.setattr(mcp_server, "UPLOAD_SECONDS", 0.2)
    monkeypatch.setattr(mcp_server, "create_case", slow_save)
    async with demo.connect() as client:
        args = await ticket(client)
        await saved(client, args, await client.call_tool(CREATE, args))


@local
async def test_serve_stops_with_unfinished_upload(tmp_path):
    """Stop the real CLI server while an authenticated body is still pending."""
    from wardbook.models import open_database

    with open_database(tmp_path / "wardbook.db").begin() as db:
        token = new_token(db, "agents")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        """
import uvicorn
from wardbook.setup import main

run = uvicorn.run

def serve_local(app, **options):
    options.update(host="127.0.0.1", port=0)
    run(app, **options)

uvicorn.run = serve_local
main()
""",
        "serve",
        env={
            **os.environ,
            "WARDBOOK_DATA": str(tmp_path),
            "WARDBOOK_HOSTS": "localhost",
        },
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(20):
            await process.stderr.readuntil(b"Uvicorn running on http://127.0.0.1:")
            port = int(await process.stderr.readuntil(b" "))
            async with unfinished_upload(port, token):
                process.terminate()
                async with asyncio.timeout(9):
                    await process.wait()
                assert b"Application shutdown complete" in await process.stderr.read()
    finally:
        if process.returncode is None:
            process.kill()
            await asyncio.wait_for(process.wait(), 5)


async def test_concurrent_users(demo):
    """Deliver a JSON number or null to the connected app."""
    async with demo.connect() as client:
        for name, site, expected in (
            ("Nile Crest Hospital", "Cairo", 120),
            ("Harborlight Clinic", "Beirut", None),
        ):
            rows = await read(
                client,
                "SELECT ConcurrentUsers__c FROM Account "
                f"WHERE Name = '{name}' AND Site = '{site}'",
            )
            assert [row["ConcurrentUsers__c"] for row in rows] == [expected]


async def test_users_numeric_query(demo):
    """Check numeric filtering and field errors across the MCP boundary."""
    query = "SELECT ConcurrentUsers__c FROM Account WHERE ConcurrentUsers__c "
    async with demo.connect() as client:
        rows = await read(client, query + "> 30 ORDER BY ConcurrentUsers__c DESC")
        assert [row["ConcurrentUsers__c"] for row in rows] == [120, 80, 45]
        result = await client.call_tool(QUERY, {"query": query + "= 'many'"})
        message = failure(result, "INVALID_FIELD", ["ConcurrentUsers__c"])
        assert "whole number without quotes" in message and "30" in message
