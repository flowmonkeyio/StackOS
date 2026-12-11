"""Bounded JSON selectors shared by SQLite and Postgres queries."""

from typing import Any

from sqlalchemy import JSON, Boolean, String, func
from sqlalchemy import cast as sa_cast
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.visitors import InternalTraversal


def json_value(column: Any, *path: str | int) -> Any:
    """Keep JSON paths literal so SQLite can use matching expression indexes."""
    if not path:
        return column
    index = path[0] if len(path) == 1 else tuple(path)
    selected = column[index]
    selected.right = selected.right.render_literal_execute()
    return selected


class json_document(FunctionElement):
    """Treat existing serialized JSON text as a document without changing storage."""

    type = JSON()
    inherit_cache = True


@compiles(json_document)
def _sqlite_json_document(element: json_document, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    return compiler.process(column, **kwargs)


@compiles(json_document, "postgresql")
def _postgres_json_document(element: json_document, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    return f"CAST({compiler.process(column, **kwargs)} AS JSON)"


class json_kind(FunctionElement):
    """JSON type names used by retained admission checks, including missing vs null."""

    type = String()
    inherit_cache = True
    _traverse_internals = FunctionElement._traverse_internals.copy()
    _traverse_internals.append(("path", InternalTraversal.dp_plain_obj))

    def __init__(self, column: Any, *path: str | int) -> None:
        self.path = tuple(path)
        super().__init__(column)


@compiles(json_kind)
def _sqlite_json_kind(element: json_kind, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    if element.path:
        # Paths come only from code-defined keys, never request interpolation.
        import json

        selected = "$" + "".join(
            f"[{key}]" if isinstance(key, int) else "." + json.dumps(key) for key in element.path
        )
        sql += ", " + compiler.render_literal_value(selected, String())
    return f"json_type({sql})"


def _postgres_json_type_sql(sql: str) -> str:
    kind = f"json_typeof({sql})"
    text = f"({sql} #>> '{{}}')"
    return (
        f"(CASE {kind} WHEN 'string' THEN 'text' "
        f"WHEN 'boolean' THEN {text} "
        f"WHEN 'number' THEN CASE WHEN {text} ~ '^-?[0-9]+$' "
        f"THEN 'integer' ELSE 'real' END ELSE {kind} END)"
    )


@compiles(json_kind, "postgresql")
def _postgres_json_kind(element: json_kind, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    selected = json_value(column, *element.path)
    return _postgres_json_type_sql(compiler.process(selected, **kwargs))


class json_scalar_text(FunctionElement):
    """Extract a scalar JSON member as text on both SQLite and PostgreSQL."""

    type = String()
    inherit_cache = True


@compiles(json_scalar_text)
def _sqlite_json_scalar_text(
    element: json_scalar_text, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    return f"CAST({compiler.process(column, **kwargs)} AS TEXT)"


@compiles(json_scalar_text, "postgresql")
def _postgres_json_scalar_text(
    element: json_scalar_text, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    return f"({compiler.process(column, **kwargs)} #>> '{{}}')"


class json_array_members(FunctionElement):
    """Expand arrays into JSON value/type columns; other shapes have no members."""

    inherit_cache = True


@compiles(json_array_members)
def _sqlite_json_array_members(
    element: json_array_members, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    return f"json_each(CASE WHEN json_type({sql}) = 'array' THEN {sql} ELSE '[]' END)"


@compiles(json_array_members, "postgresql")
def _postgres_json_array_members(
    element: json_array_members, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    return (
        f"LATERAL (SELECT value, {_postgres_json_type_sql('value')} AS type "
        "FROM json_array_elements("
        f"CASE WHEN json_typeof({sql}) = 'array' THEN {sql} ELSE '[]'::json END))"
    )


class json_object_members(FunctionElement):
    """Expand JSON objects into key/value/type columns; other shapes have no members."""

    inherit_cache = True


@compiles(json_object_members)
def _sqlite_json_object_members(
    element: json_object_members, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    return f"json_each(CASE WHEN json_type({sql}) = 'object' THEN {sql} ELSE '{{}}' END)"


@compiles(json_object_members, "postgresql")
def _postgres_json_object_members(
    element: json_object_members, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    return (
        f"LATERAL (SELECT key, value, {_postgres_json_type_sql('value')} AS type "
        "FROM json_each("
        f"CASE WHEN json_typeof({sql}) = 'object' THEN {sql} ELSE '{{}}'::json END))"
    )


class text_regexp_fullmatch(FunctionElement):
    """Portable full-string regex predicate for SQLite REGEXP and PostgreSQL ~."""

    type = Boolean()
    inherit_cache = True
    _traverse_internals = FunctionElement._traverse_internals.copy()
    _traverse_internals.append(("pattern", InternalTraversal.dp_plain_obj))

    def __init__(self, column: Any, pattern: str) -> None:
        self.pattern = pattern
        super().__init__(column)


@compiles(text_regexp_fullmatch)
def _sqlite_text_regexp_fullmatch(
    element: text_regexp_fullmatch, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    pattern = compiler.render_literal_value(f"(?:{element.pattern})\\Z", String())
    return f"({sql} REGEXP {pattern})"


@compiles(text_regexp_fullmatch, "postgresql")
def _postgres_text_regexp_fullmatch(
    element: text_regexp_fullmatch, compiler: SQLCompiler, **kwargs: Any
) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    pattern = compiler.render_literal_value(element.pattern, String())
    return f"({sql} ~ {pattern})"


def _dialect_name(session_or_dialect: Any) -> str:
    if isinstance(session_or_dialect, str):
        return session_or_dialect
    if hasattr(session_or_dialect, "require_session"):
        session_or_dialect = session_or_dialect.require_session()
    if hasattr(session_or_dialect, "get_bind"):
        bind = session_or_dialect.get_bind()
        return str(bind.dialect.name)
    if hasattr(session_or_dialect, "dialect"):
        return str(session_or_dialect.dialect.name)
    if hasattr(session_or_dialect, "name"):
        return str(session_or_dialect.name)
    return "sqlite"


def json_is_object(session_or_dialect: Any, column: Any) -> Any:
    """Dialect-safe predicate checking whether a JSON column stores a JSON object."""
    if _dialect_name(session_or_dialect) == "postgresql":
        return func.json_typeof(sa_cast(column, JSON)) == "object"
    return func.json_type(column) == "object"


class json_text(FunctionElement):
    """Extract a JSON member as text on both SQLite and PostgreSQL.

    Works uniformly on both ``JSON`` and serialized-JSON ``Text`` columns.
    """

    type = String()
    inherit_cache = True
    _traverse_internals = FunctionElement._traverse_internals.copy()
    _traverse_internals.append(("path", InternalTraversal.dp_plain_obj))

    def __init__(self, column: Any, *path: str | int) -> None:
        self.path = tuple(path)
        super().__init__(column)


@compiles(json_text)
def _sqlite_json_text(element: json_text, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    if element.path:
        import json as _json

        selected = "$" + "".join(
            f"[{key}]" if isinstance(key, int) else "." + _json.dumps(key) for key in element.path
        )
        path_sql = compiler.render_literal_value(selected, String())
        return f"CAST(json_extract({sql}, {path_sql}) AS TEXT)"
    return f"CAST({sql} AS TEXT)"


@compiles(json_text, "postgresql")
def _postgres_json_text(element: json_text, compiler: SQLCompiler, **kwargs: Any) -> str:
    (column,) = element.clauses
    sql = compiler.process(column, **kwargs)
    col_type = getattr(column, "type", None)
    json_sql = sql if isinstance(col_type, JSON) else f"CAST({sql} AS JSON)"
    if element.path:
        import json as _json

        path_elems = ",".join(_json.dumps(str(key)) for key in element.path)
        path_literal = compiler.render_literal_value("{" + path_elems + "}", String())
        return f"({json_sql} #>> {path_literal})"
    return f"({json_sql} #>> '{{}}')"
