"""Read a limited SOQL SELECT using only public fields and bound values."""

import json
import operator
import re
from datetime import UTC, date, datetime

from lark import Lark, UnexpectedInput
from sqlalchemy import String, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from wardbook.models import Account, Asset, Case, Country
from wardbook.records import MAX_ERROR_NAME, RecordError

MAX_RECORDS = 2000
MAX_RESULT_BYTES = 1024 * 1024


def compact_json(value):
    """Use the same UTF-8 JSON representation for sizing and tool output."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


_PARSER = Lark(
    r"""
    start: _SELECT fields _FROM NAME where? order? limit?
    fields: FIELD ("," FIELD)*
    where: _WHERE condition (_AND condition)*
    condition: FIELD OP (STRING | BARE)
    order: _ORDER _BY FIELD DIRECTION?
    limit: _LIMIT /[0-9]+\b/
    _SELECT: /select\b/i
    _FROM: /from\b/i
    _WHERE: /where\b/i
    _AND: /and\b/i
    _ORDER: /order\b/i
    _BY: /by\b/i
    _LIMIT: /limit\b/i
    DIRECTION: /(?:asc|desc)\b/i
    NAME: /[A-Za-z_][A-Za-z_0-9]*/
    FIELD: NAME ("." NAME)?
    OP: "=" | "!=" | "<" | ">" | "<=" | ">="
    STRING: /'(?:[^'\\\r\n]|\\[^\r\n])*'/
    BARE: /[A-Za-z0-9_:+.-]+/
    %ignore /[ \t\r\n]+/
    """,
    parser="lalr",
    g_regex_flags=re.ASCII,
)

_OBJECTS = {"account": Account, "asset": Asset, "case": Case}
_PUBLIC = {
    Account: "Name Site BillingCountry ContractEndDate__c ConcurrentUsers__c",
    Asset: "AccountId Product__c Version__c",
    Case: (
        "CaseNumber Status AccountId SuppliedName SuppliedEmail Product__c "
        "ProductVersion__c Subject Description Transcript__c Type OriginalType__c "
        "EscalationReason__c EscalationKey__c Language__c Resolution__c"
    ),
}
_OPERATORS = {
    "=": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
}
_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\a",
    "f": "\f",
    "'": "'",
    '"': '"',
    "\\": "\\",
}


def _malformed(message):
    """Report syntax errors without returning the query."""
    return RecordError("MALFORMED_QUERY", message, [])


def _syntax_error(text, error):
    """Identify the offending construct, including functions and subqueries."""
    if getattr(error, "token", None) is not None and error.token.type == "$END":
        return _malformed("The query ends too soon.")
    pos = error.pos_in_stream
    tail = text[pos:]
    if re.match(r"\(\s*select\b", tail, re.IGNORECASE):
        return _malformed("A subquery is not supported.")
    if tail.startswith("("):
        words = re.findall(r"\w+", text[:pos])
        if words and words[-1].lower() not in ("select", "where", "and"):
            return _malformed(f"Unsupported function {words[-1][:MAX_ERROR_NAME]}.")
        return _malformed("Parentheses are not supported.")
    if tail.startswith(("'", '"')) or (
        pos and text[pos - 1] == "'" and re.match(r"\w+(?:\s+\w+)*'", tail)
    ):
        return _malformed(
            r"Use single quotes around text. Write an apostrophe as \', for example 'O\'Neil'."
        )
    part = re.match(r"\w+|.", tail)[0]
    return _malformed(f"Unsupported query part: {part[:MAX_ERROR_NAME]}.")


def _parse(text):
    """Bound work before parsing and before building SQLite expressions."""
    if not isinstance(text, str) or len(text) > 16384:
        raise _malformed("Provide query text of at most 16384 characters.")
    if not text.strip():
        raise _malformed("The query is empty.")
    try:
        text.encode()
        fields, source, *clauses = _PARSER.parse(text).children
    except UnicodeEncodeError:
        raise _malformed("The query contains invalid Unicode.") from None
    except UnexpectedInput as error:
        raise _syntax_error(text, error) from None
    if source.lower() not in _OBJECTS:
        raise _malformed(f"Unsupported object {source[:MAX_ERROR_NAME]}.")
    return (
        _OBJECTS[source.lower()],
        fields.children,
        {c.data: c.children for c in clauses},
    )


def _fields(model):
    """Index fixed expressions by public name, retaining canonical spelling."""
    fields = {}
    tables = (Account,) if model is Account else (model, Account)
    for table in tables:
        prefix = "" if table is model else "Account."
        names = "Id CreatedDate " + _PUBLIC[table]
        columns = {}
        for name in names.split():
            column = getattr(table, name)
            if column.nullable and column.type.python_type is str:
                column = func.nullif(column, "", type_=column.type)
            columns[name] = column
        if table is Account:
            columns["Zone__c"] = Country.Zone
            columns["ContractActive__c"] = (
                Account.ContractEndDate__c >= datetime.now(UTC).date()
            )
        for name, column in columns.items():
            name = prefix + name
            fields[name.lower()] = (name, column)
    return fields


def _lookup(fields, field):
    """Resolve selections, filters and sorts against the same allowlist."""
    if field.lower() not in fields:
        field = field[:MAX_ERROR_NAME]
        raise RecordError("INVALID_FIELD", f"Cannot read field {field}.", [field])
    return fields[field.lower()]


def _escape(match):
    """Decode one SOQL escape, excluding LIKE-only sequences."""
    code = match[1]
    if len(code) == 5:
        return chr(int(code[1:], 16))
    if code.lower() not in _ESCAPES:
        raise _malformed("Unsupported string escape.")
    return _ESCAPES[code.lower()]


def _value(name, kind, token):
    """Accept only literals of the selected field's type."""
    if token.lower() == "null":
        return None
    try:
        if kind is str and token.type == "STRING":
            value = re.sub(r"\\(u[0-9a-fA-F]{4}|.)", _escape, token[1:-1])
            value.encode()
            return value
        if kind is int and re.fullmatch(r"-?[0-9]+", token):
            digits = token.removeprefix("-").lstrip("0") or "0"
            if len(digits) <= 19:
                value = -int(digits) if token.startswith("-") else int(digits)
                if -(2**63) <= value < 2**63:
                    return value
            raise RecordError(
                "INVALID_FIELD",
                f"Number too large for {name}. Use a signed 64-bit whole number without quotes, such as 30.",
                [name],
            )
        if kind is bool and token.lower() in ("true", "false"):
            return token.lower() == "true"
        if kind is date and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", token):
            return date.fromisoformat(token)
        if kind is datetime and re.fullmatch(
            r"\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):\d\d:\d\d(?:\.\d{3}\+0000|Z|[+-]\d\d:[0-5]\d)",
            token,
        ):
            return datetime.fromisoformat(token).astimezone(UTC).replace(tzinfo=None)
    except ValueError, OverflowError:
        pass
    expected = {
        str: "text in quotes, such as 'Cairo'",
        date: "a date without quotes, such as 2030-02-01",
        datetime: "a date and time without quotes, such as 2030-02-01T12:00:00Z",
        bool: "true or false without quotes",
        int: "a whole number without quotes, such as 30",
    }
    raise RecordError("INVALID_FIELD", f"Use {expected[kind]} for {name}.", [name])


def _comparable(column):
    """Use the same text order in WHERE and ORDER BY."""
    if column.type.python_type is str:
        # Keep SQLite from substituting a binary join key for a collated field.
        return cast(column, String).collate("UNICODE_NOCASE")
    return column


def _condition(fields, field, op, token):
    """Translate one comparison, including SOQL's empty-field inequality."""
    name, column = _lookup(fields, field)
    value = _value(name, column.type.python_type, token)
    if value is None and op not in ("=", "!="):
        raise _malformed(f"Use = or != with null instead of {op}.")
    if isinstance(value, bool):
        value = literal(value)
    comparison = _OPERATORS[op](_comparable(column), value)
    if op == "!=" and value is not None:
        return or_(comparison, column.is_(None))
    return comparison


def _statement(model, fields, selected, clauses):
    """Join related values once and apply the optional clauses."""
    statement = select(*(column for _, column in selected)).select_from(model)
    if model is not Account:
        statement = statement.join(Account, model.AccountId == Account.Id)
    statement = statement.join(Country, Account.BillingCountry == Country.Name)
    conditions = clauses.get("where", [])
    if len(conditions) > 100:
        raise _malformed("Use at most 100 conditions.")
    for condition in conditions:
        statement = statement.where(_condition(fields, *condition.children))
    if order := clauses.get("order"):
        column = _comparable(_lookup(fields, order[0])[1])
        if len(order) == 2 and order[1].lower() == "desc":
            column = column.desc()
        statement = statement.order_by(column)
    if limit := clauses.get("limit"):
        if len(limit[0]) > 18:
            raise _malformed("LIMIT is too large.")
        statement = statement.limit(int(limit[0]))
    return statement


def _record(model, selected, row):
    """Convert a projected row to Salesforce JSON with nested parent fields."""
    record = {"attributes": {"type": model.__tablename__}}
    for (name, _), value in zip(selected, row):
        if isinstance(value, datetime):
            value = value.isoformat(timespec="milliseconds") + "+0000"
        elif isinstance(value, date):
            value = value.isoformat()
        target = record
        if "." in name:
            target = record.setdefault("Account", {"attributes": {"type": "Account"}})
            name = name.split(".")[1]
        target[name] = value
    return record


def run_query(session: Session, text: str) -> dict:
    """Read stored values without flushing or committing the caller's session."""
    model, names, clauses = _parse(text)
    fields = _fields(model)
    selected = []
    seen = set()
    for field in names:
        name, column = _lookup(fields, field)
        if name in seen:
            raise _malformed(f"Field {name} was selected twice.")
        seen.add(name)
        selected.append((name, column))
    statement = _statement(model, fields, selected, clauses)
    records = []
    result = {"totalSize": 0, "done": True, "records": records}
    size = len(compact_json(result))
    with session.connection().execute(statement) as rows:
        for row in rows:
            record = _record(model, selected, row)
            size += len(compact_json(record).encode()) + bool(records)
            count = len(records) + 1
            if count > MAX_RECORDS or size + len(str(count)) - 1 > MAX_RESULT_BYTES:
                raise _malformed("Result too large. Add conditions or a LIMIT.")
            records.append(record)
    result["totalSize"] = len(records)
    return result
