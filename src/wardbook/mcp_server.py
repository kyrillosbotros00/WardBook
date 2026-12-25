"""Stateless Streamable HTTP for the two Salesforce-compatible tools."""

import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager

from anyio import CapacityLimiter, to_thread
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.transport_security import (
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request
from starlette.responses import Response

from wardbook.access import check_token
from wardbook.query import compact_json, run_query
from wardbook.records import MAX_ERROR_NAME, RecordError, create_case

# The SDK can log whole protocol messages and validation errors.
logging.getLogger("mcp").setLevel(logging.CRITICAL + 1)

PATH = "/platform/mcp/v1/platform/sobject-mutations"
REQUEST_BYTES = 2 * 1024 * 1024
DATABASE_CALLS = 4
MAX_REQUESTS = 64
UPLOAD_SECONDS = 30
DEFAULT_HOSTS = "localhost,127.0.0.1,wardbook"


def transport_security():
    """Allow explicit host names with or without a port."""
    hosts = [h.strip() for h in os.getenv("WARDBOOK_HOSTS", DEFAULT_HOSTS).split(",")]
    label = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
    for host in hosts:
        if len(host) > 253 or not all(label.fullmatch(p) for p in host.split(".")):
            raise ValueError(
                "WARDBOOK_HOSTS needs comma-separated host names without ports."
            )
    allowed = hosts + [f"{h}:*" for h in hosts]
    return TransportSecuritySettings(
        allowed_hosts=allowed,
        allowed_origins=[f"{s}://{h}" for h in allowed for s in ("http", "https")],
    )


def tool(name, description, **fields):
    """Publish required arguments under their exact wire names."""
    return types.Tool(
        name=name,
        description=description,
        input_schema={
            "type": "object",
            "properties": {k: {"type": v} for k, v in fields.items()},
            "required": list(fields),
            "additionalProperties": False,
        },
    )


async def list_tools(ctx, params):
    """Expose reads and ticket creation only."""
    return types.ListToolsResult(
        tools=[
            tool(
                "soqlQuery",
                "Read Account, Asset or Case records with a SOQL SELECT. "
                "No joins beyond Account fields, updates or deletes.",
                query="string",
            ),
            tool(
                "createSobjectRecord",
                "Open a Case from a field map. Cannot set status or team, "
                "create other objects, update or delete records.",
                **{"sobject-name": "string", "body": "object"},
            ),
        ]
    )


def validate_arguments(name, args):
    """Return Salesforce errors for invalid tool arguments."""
    if name == "soqlQuery":
        required = ("query",)
    elif name == "createSobjectRecord":
        required = ("sobject-name", "body")
    else:
        raise RecordError("INVALID_FIELD", "Unknown tool.", [])
    for field in required:
        if field not in args:
            raise RecordError(
                "REQUIRED_FIELD_MISSING", f"{field} is required.", [field]
            )
    for field in args:
        if field not in required:
            raise RecordError(
                "INVALID_FIELD", "Unexpected argument.", [field[:MAX_ERROR_NAME]]
            )
    if name == "createSobjectRecord":
        if args["sobject-name"] != "Case":
            raise RecordError(
                "INSUFFICIENT_ACCESS_OR_READONLY",
                "Only Case creation is allowed.",
                ["sobject-name"],
            )
        if not isinstance(args["body"], dict):
            raise RecordError("INVALID_FIELD", "Supply a field map for body.", ["body"])


class Endpoint:
    """Share one capacity limit between token checks and tool calls."""

    def __init__(self, sessions, log_failure):
        self.log_failure = log_failure
        self.sessions = sessions
        self.slots = CapacityLimiter(DATABASE_CALLS)
        self.security = transport_security()

    @asynccontextmanager
    async def lifespan(self, app):
        """Give each ASGI lifespan its own single-use SDK manager."""
        server = Server(
            "WardBook", on_list_tools=list_tools, on_call_tool=self.call_tool
        )
        http = server.streamable_http_app(
            streamable_http_path=PATH,
            stateless_http=True,
            json_response=True,
            json_cancel_on_disconnect=True,
            max_request_body_size=REQUEST_BYTES,
            transport_security=self.security,
        )
        async with server.session_manager.run():
            yield {"mcp_http": http}

    def execute(self, name, args):
        """Validate wire arguments and commit only successful operations."""
        validate_arguments(name, args)
        with self.sessions.begin() as db:
            if name == "soqlQuery":
                data = run_query(db, args["query"])
            else:
                case = create_case(db, args["body"])
                data = {"id": case.Id, "success": True, "errors": []}
        return types.CallToolResult(
            structured_content=data,
            content=[types.TextContent(type="text", text=compact_json(data))],
        )

    async def call_tool(self, ctx, params):
        """Map domain failures to Salesforce errors without exposing internals."""
        try:
            return await to_thread.run_sync(
                self.execute, params.name, params.arguments or {}, limiter=self.slots
            )
        except RecordError as error:
            problem = error
        except Exception as error:  # noqa: BLE001 - redact all unexpected tool failures
            self.log_failure(error)
            problem = RecordError(
                "UNKNOWN_EXCEPTION", "The request failed. Try again.", []
            )
        text = json.dumps(
            [
                {
                    "errorCode": problem.code,
                    "message": problem.message,
                    "fields": problem.fields,
                }
            ]
        )
        return types.CallToolResult(
            is_error=True, content=[types.TextContent(type="text", text=text)]
        )

    def authorized(self, token):
        """Look up the current digest in a worker-owned session."""
        with self.sessions() as db:
            return check_token(db, token)

    async def reject(self, scope):
        """Check credentials before the transport reads even one body chunk."""
        request = Request(scope)
        headers = request.headers
        host = headers.get("host", "")
        expected = f"{scope['scheme']}://{host}".lower()
        origins = headers.getlist("origin")
        if origins and (len(origins) != 1 or origins[0].lower() != expected):
            return Response(status_code=403)
        # The SDK also matches its literal ":*" allowlist entries.
        if host.endswith(":*"):
            return Response(status_code=421)
        security = TransportSecurityMiddleware(self.security)
        if refusal := await security.validate_request(request):
            return refusal
        auth = headers.getlist("authorization")
        match = len(auth) == 1 and re.fullmatch(
            r"(?i:Bearer) ([A-Za-z0-9_-]+)", auth[0]
        )
        try:
            if not match or not await to_thread.run_sync(
                self.authorized, match[1], limiter=self.slots
            ):
                return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        except SQLAlchemyError:
            return Response(status_code=503)


async def handle_upload(scope, receive, send):
    """Stop the upload clock before the SDK dispatches the completed body."""
    deadline = asyncio.timeout(UPLOAD_SECONDS)

    async def read_chunk():
        message = await receive()
        if not message.get("more_body", False):
            deadline.reschedule(None)
        return message

    try:
        async with deadline:
            await scope["state"]["mcp_http"](scope, read_chunk, send)
    except TimeoutError:
        if not deadline.expired():
            raise
        await Response(status_code=408)(scope, receive, send)


class Dispatch:
    """Send every path except the exact MCP endpoint through staff middleware."""

    def __init__(self, app, endpoint):
        self.staff = app
        self.endpoint = endpoint
        self.active = 0

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["path"] != PATH
            or scope.get("raw_path", PATH.encode()) != PATH.encode()
        ):
            return await self.staff(scope, receive, send)
        if self.active >= MAX_REQUESTS:
            busy = Response(status_code=503, headers={"Retry-After": "1"})
            return await busy(scope, receive, send)
        self.active += 1
        try:
            target = await self.endpoint.reject(scope) or handle_upload
            await target(scope, receive, send)
        finally:
            self.active -= 1
