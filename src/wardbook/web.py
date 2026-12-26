"""Staff sign-in, customer and ticket pages."""

import json
import logging
import secrets
import traceback
from asyncio import Semaphore
from datetime import date
from hashlib import sha256
from http import HTTPStatus
from pathlib import Path
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.middleware.exceptions import ExceptionMiddleware

from wardbook import mcp_server, records
from wardbook.access import PRODUCTS, check_password
from wardbook.models import Account, Case, Country, Staff, open_database

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
pages = APIRouter()
LIFETIME = 12 * 3600


def render(request, name, status=200, **context):
    """Render local HTML without caching private pages."""
    return templates.TemplateResponse(
        request, name + ".html", context, status, headers={"Cache-Control": "no-store"}
    )


def unavailable(request, error):
    """Keep storage details out of browser responses."""
    return render(
        request,
        "error",
        503,
        title="Database unavailable",
        error="WardBook cannot reach the database. Try again in a moment.",
    )


def login_key(request):
    """Identify a signed browser session without accessing the database."""
    state = request.app.state
    try:
        nonce = state.signer.loads(request.cookies.get("session", ""), max_age=LIFETIME)
    except BadData:
        return None
    return sha256(nonce.encode()).digest()


def identify(request):
    """Look up the current staff account for a live login."""
    state = request.app.state
    username, expires = state.logins.get(login_key(request), (None, 0))
    if expires > monotonic():
        with state.sessions() as db:
            return db.get(Staff, username)
    return None


def logout(request):
    """Revoke the login even if another browser has the cookie."""
    request.app.state.logins.pop(login_key(request), None)
    response = RedirectResponse("/sign-in", 303)
    if "session" in request.cookies:
        response.delete_cookie("session")
    return response


def foreign_write(request):
    """Require at least one same-origin signal and reject conflicting headers."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return False
    sites = request.headers.getlist("sec-fetch-site")
    origins = request.headers.getlist("origin")
    expected = f"{request.scope['scheme']}://{request.headers.get('host', '')}"
    if not sites and not origins:
        return True
    if sites and sites != ["same-origin"]:
        return True
    return bool(origins) and (
        len(origins) != 1 or origins[0].lower() != expected.lower()
    )


def page_error(request, error):
    """Render routing and request errors without echoing submitted values."""
    status = error.status_code if isinstance(error, StarletteHTTPException) else 422
    message = {
        404: "Check the address or return to Customers.",
        405: "Use the button on the page to submit this change.",
        415: "Use the form on this page.",
    }.get(status, "Check your request and try again.")
    response = render(
        request, "error", status, title=HTTPStatus(status).phrase, error=message
    )
    if isinstance(error, StarletteHTTPException) and error.headers:
        response.headers.update(error.headers)
    return response


def log_failure(error):
    """Log the failure location without its message, locals or submitted values."""
    frames = traceback.extract_tb(error.__traceback__)
    origin = frames[-1]
    location = f"{Path(origin.filename).name}:{origin.lineno} {origin.name}"
    for frame in reversed(frames):
        path = Path(frame.filename)
        if path.is_relative_to(HERE):
            if frame is not origin:
                location += f" from {path.name}:{frame.lineno} {frame.name}"
            break
    logging.getLogger("uvicorn.error").error(
        "Unhandled %s at %s", type(error).__name__, location
    )


def unexpected_failure(request, error):
    """Show a generic staff error page after logging the location."""
    log_failure(error)
    return render(
        request,
        "error",
        500,
        title="Something went wrong",
        error="Try again in a moment.",
    )


def create_app(folder: Path) -> FastAPI:
    """Give each server process its own signing key and live sessions."""
    sessions = open_database(folder / "wardbook.db")
    endpoint = mcp_server.Endpoint(sessions, log_failure)
    app = FastAPI(openapi_url=None, lifespan=endpoint.lifespan)
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=64 * 1024)
    app.state.sessions = sessions
    app.state.signer = URLSafeTimedSerializer(secrets.token_bytes(32))
    app.state.logins = {}
    app.state.password_slots = Semaphore(2)
    app.add_exception_handler(StarletteHTTPException, page_error)
    app.add_exception_handler(RequestValidationError, page_error)
    app.add_exception_handler(SQLAlchemyError, unavailable)

    @app.middleware("http")
    async def require_staff(request, call_next):
        """Protect new routes by default, including all write methods."""
        if request.scope["path"] not in ("/sign-in", "/static/style.css"):
            try:
                staff = await run_in_threadpool(identify, request)
            except SQLAlchemyError as error:
                return unavailable(request, error)
            if staff is None:
                return logout(request)
            request.state.staff = staff
        response = await call_next(request)
        if response.status_code == 413:
            return render(
                request,
                "error",
                413,
                title="Form too large",
                error="Shorten the text and submit the form again.",
            )
        return response

    app.add_middleware(ExceptionMiddleware, handlers={Exception: unexpected_failure})

    @app.middleware("http")
    async def browser_policy(request, call_next):
        """Apply origin checks before dispatch and browser protections on every reply."""
        if foreign_write(request):
            response = render(
                request,
                "error",
                403,
                title="Form refused",
                error="Open WardBook and submit the form there.",
            )
        else:
            response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    app.include_router(pages)
    app.add_middleware(mcp_server.Dispatch, endpoint=endpoint)
    return app


async def read_form(request: Request):
    """Accept the URL-encoded forms sent by these pages."""
    if (
        request.headers.get("content-type", "").split(";")[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415, "Use the form on this page.")
    return dict(await request.form())


Form = Annotated[dict, Depends(read_form)]


@pages.get("/static/style.css")
def stylesheet():
    """Serve only the local style sheet."""
    return FileResponse(HERE / "static" / "style.css")


@pages.get("/sign-in")
def sign_in(request: Request):
    """Show the staff login form."""
    return render(request, "login")


@pages.post("/sign-in")
async def authenticate(request: Request, form: Form):
    """Keep password hashing off the event loop."""
    state = request.app.state

    def verify():
        """Read credentials in the worker's own database session."""
        with state.sessions() as db:
            return check_password(
                db, form.get("username", ""), form.get("password", "")
            )

    async with state.password_slots:
        staff = await run_in_threadpool(verify)
    if staff is None:
        return render(
            request,
            "login",
            401,
            error="Check your username and password and try again.",
        )
    state.logins.pop(login_key(request), None)
    now = monotonic()
    state.logins = {key: entry for key, entry in state.logins.items() if entry[1] > now}
    nonce = secrets.token_urlsafe()
    state.logins[sha256(nonce.encode()).digest()] = (staff.username, now + LIFETIME)
    response = RedirectResponse("/tickets", 303)
    response.set_cookie(
        "session",
        state.signer.dumps(nonce),
        max_age=LIFETIME,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return response


@pages.post("/sign-out")
async def sign_out(request: Request):
    """Consume the size-limited body before revoking the login."""
    await request.body()
    return logout(request)


@pages.get("/")
def home():
    """Open the ticket list."""
    return RedirectResponse("/tickets", 303)


@pages.get("/customers")
def customers(request: Request, q: str = ""):
    """Match literal Unicode substrings in all three lookup fields."""
    term = q.strip().casefold()
    with request.app.state.sessions() as db:
        rows = db.execute(
            select(Account, Country.Zone)
            .outerjoin(Country)
            .order_by(Account._branch_key)
        )
        matches = [
            (row, zone)
            for row, zone in rows
            if any(
                term in value.casefold()
                for value in (row.Name, row.Site, row.BillingCountry)
            )
        ]
        return render(request, "customers", customers=matches, q=q)


def revision(record):
    """Fingerprint the editable fields of the displayed record."""
    if isinstance(record, Case):
        values = [record.Id, record.Status, record.Type, record.Resolution__c]
    else:
        values = profile_values(record)
    return sha256(json.dumps(values).encode()).hexdigest()


def profile_values(account):
    """Fingerprint the branch and installation identities as displayed."""
    products = sorted((a.Id, a.Product__c, a.Version__c) for a in account.assets)
    return [
        account.Id,
        account.Name,
        account.Site,
        account.BillingCountry,
        account.ContractEndDate__c.isoformat(),
        account.ConcurrentUsers__c,
        products,
    ]


def customer_form(
    request, db, account=None, form=None, status=200, error=None, checked_revision=None
):
    """Keep rejected values, including invalid dates."""
    current = checked_revision or (revision(account) if account else "")
    countries = db.scalars(select(Country.Name).order_by(Country.Name)).all()
    return render(
        request,
        "customer_form",
        status,
        account=account,
        countries=countries,
        values=form if form is not None else account or {},
        revision=current,
        conflict=account and form is not None and form.get("revision") != current,
        error=error,
    )


def profile(
    request, db, account, form=None, status=200, error=None, checked_revision=None
):
    """List the versions and offer only uninstalled products."""
    installed = {asset.Product__c: asset for asset in account.assets}
    available = [name for name in PRODUCTS if name not in installed]
    return render(
        request,
        "profile",
        status,
        account=account,
        installed=installed,
        cases=ticket_rows(db, account_id=account.Id),
        available=available,
        revision=checked_revision or revision(account),
        form=form if status == 422 else {},
        rejected=form if status == 409 else None,
        error=error,
    )


def save_customer(db, account, form):
    """Convert the browser's calendar date before applying profile rules."""
    fields = form.copy()
    end = fields.get("ContractEndDate__c")
    if end:
        try:
            parsed = date.fromisoformat(end)
            if parsed.isoformat() != end:
                raise ValueError
        except ValueError:
            raise records.RecordError(
                "INVALID_FIELD",
                "Enter a valid contract end date in YYYY-MM-DD format.",
                ["ContractEndDate__c"],
            ) from None
        fields["ContractEndDate__c"] = parsed
    return records.save_account(db, fields, account)


def save_product(db, account, form):
    """Resolve the selected product only within this branch."""
    name = form.get("Product__c")
    version = form.get("Version__c")
    action = form.get("action")
    if action == "add":
        records.add_asset(db, account, name, version)
        return account
    asset = next((a for a in account.assets if a.Product__c == name), None)
    if not asset or action not in ("change", "remove"):
        raise records.RecordError(
            "INVALID_FIELD", "Choose an installed product.", ["Product__c"]
        )
    if action == "change":
        records.change_version(db, asset, version)
    else:
        records.remove_asset(db, asset)
    return account


def not_found(request):
    """Explain how to recover from a missing record."""
    if request.scope["path"].startswith("/tickets/"):
        return render(
            request,
            "error",
            404,
            title="Not found",
            error="Check the number or return to Tickets.",
        )
    return render(
        request,
        "error",
        404,
        title="Not found",
        error="This branch no longer exists. Search Customers again.",
    )


def submit(request, identifier, form, save, show, *, ticket=False):
    """Check the displayed revision under the same write lock as the save."""
    with request.app.state.sessions() as db:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if ticket:
            record = find_ticket(db, identifier)
            label = "ticket"
        else:
            record = db.get(Account, identifier) if identifier else None
            label = "profile"
        if identifier and not record:
            return not_found(request)
        checked_revision = revision(record) if record else None
        if record and checked_revision != form.get("revision"):
            return show(
                request,
                db,
                record,
                form,
                409,
                f"This {label} changed. Review the latest {label} before saving again.",
            )
        try:
            saved = save(db, record, form)
        except records.RecordError as error:
            db.rollback()
            status = 409 if error.code == "DUPLICATE_VALUE" else 422
            return show(
                request,
                db,
                record,
                form,
                status,
                error.message,
                checked_revision=checked_revision,
            )
        path = "/tickets/" + saved.CaseNumber if ticket else "/customers/" + saved.Id
        db.commit()
        return RedirectResponse(path, 303)


@pages.get("/customers/new")
@pages.get("/customers/{account_id}/edit")
def edit(request: Request):
    """Open a blank or prefilled profile."""
    account_id = request.path_params.get("account_id")
    with request.app.state.sessions() as db:
        account = db.get(Account, account_id) if account_id else None
        if account_id and not account:
            return not_found(request)
        return customer_form(request, db, account)


@pages.post("/customers/new")
@pages.post("/customers/{account_id}/edit")
def save(request: Request, form: Form):
    """Save a new or edited customer."""
    return submit(
        request,
        request.path_params.get("account_id"),
        form,
        save_customer,
        customer_form,
    )


@pages.get("/customers/{account_id}")
def detail(request: Request, account_id: str):
    """Show the current contract and installed products."""
    with request.app.state.sessions() as db:
        account = db.get(Account, account_id)
        return profile(request, db, account) if account else not_found(request)


@pages.post("/customers/{account_id}")
def products(request: Request, account_id: str, form: Form):
    """Apply a product form and reopen the branch."""
    return submit(request, account_id, form, save_product, profile)


def ticket_rows(db, account_id=None, **filters):
    """Read only the displayed columns, omitting branch names on profiles."""
    query = records.case_query(**filters).with_only_columns(
        Case.CaseNumber, Case.Subject, Case.Status
    )
    if account_id is None:
        if not filters.get("zone"):
            query = query.join(Case.account).outerjoin(Country)
        query = query.add_columns(
            Account.Name, Account.Site, Case.Product__c, Country.Zone
        )
    else:
        query = query.where(Case.AccountId == account_id)
    return db.execute(query).all()


@pages.get("/tickets")
def tickets(request: Request):
    """Default omitted filters to the signed-in team, keeping All explicit."""
    staff = request.state.staff
    filters = {
        "product": ("All", *PRODUCTS),
        "zone": ("All", *records.CASE_CHOICES["Zone__c"]),
        "status": ("All", *records.CASE_CHOICES["Status"]),
    }
    selected = {}
    for field, choices in filters.items():
        default = getattr(staff, field, None) or "All"
        values = request.query_params.getlist(field) or [default]
        if len(values) != 1 or values[0] not in choices:
            return render(
                request,
                "error",
                422,
                title="Invalid filter",
                error=f"Choose a {field} from the filters on Tickets.",
            )
        selected[field] = values[0]
    with request.app.state.sessions() as db:
        criteria = {k: v for k, v in selected.items() if v != "All"}
        return render(
            request,
            "tickets",
            filters=filters,
            selected=selected,
            cases=ticket_rows(db, **criteria),
        )


LANGUAGES = {
    "ar": "Arabic",
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "tr": "Turkish",
    "zh": "Chinese",
    "ja": "Japanese",
    "hi": "Hindi",
    "ru": "Russian",
}


def find_ticket(db, number):
    """Look up the displayed number, including leading zeroes."""
    return db.scalar(select(Case).where(Case.CaseNumber == number))


def ticket_page(
    request, db, case, form=None, status=200, error=None, checked_revision=None
):
    """Show the reported version alongside live branch details."""
    code = (case.Language__c or "").strip()
    return render(
        request,
        "ticket",
        status,
        case=case,
        account=case.account,
        revision=checked_revision or revision(case),
        choices=records.CASE_CHOICES,
        values=case if form is None else form,
        conflict=status == 409,
        error=error,
        language=LANGUAGES.get(code.lower().split("-")[0], code or "Unknown"),
    )


@pages.get("/tickets/{number}")
def ticket(request: Request, number: str):
    """Open a ticket by number."""
    with request.app.state.sessions() as db:
        case = find_ticket(db, number)
        return ticket_page(request, db, case) if case else not_found(request)


def save_ticket(db, case, form):
    """Pass only the three staff fields to the ticket rules."""
    return records.update_case(
        db,
        case,
        form.get("Status"),
        form.get("Type") or None,
        form.get("Resolution__c"),
    )


@pages.post("/tickets/{number}")
def update_ticket(request: Request, number: str, form: Form):
    """Save a reviewed ticket revision."""
    return submit(request, number, form, save_ticket, ticket_page, ticket=True)
