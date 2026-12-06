"""Generic HeavyDB table-function (UDTF) composer.

HeavyDB ships dozens of SQL table functions — ML (``kmeans``,
``linear_reg_fit``), geo (``tf_geo_rasterize``, graph pathing), raster,
torch — all invoked as ``SELECT * FROM TABLE(fn(arg, CURSOR(...)))`` with
positional, strictly-typed arguments. ``con.table_function()`` composes
that call from Python values and returns a DataFrame.

Argument mapping
----------------
Python values map onto TF argument kinds:

- ``heavyai.cursor(data, columns=None)`` — a CURSOR argument. ``data``
  is a table name (``columns`` picked, or ``*``), a raw ``SELECT``
  string (wrapped as-is), or a pandas DataFrame (staged into a temp
  table for the call).
- ``heavyai.sql(expr)`` — a verbatim SQL fragment (expressions, geo
  literals, column refs).
- ``heavyai.lit(value, type)`` — ``CAST(value AS type)`` for params the
  server's strict typing rejects as bare literals.
- ``str`` -> quoted string literal; ``int`` -> bare INTEGER literal;
  ``float`` -> ``CAST(x AS DOUBLE)`` (a bare ``0.5`` parses as DECIMAL
  and DOUBLE-typed params reject it); ``bool`` -> ``true``/``false``;
  ``None`` -> ``NULL``; ``list``/``tuple`` -> ``ARRAY[...]``.

Strict typing: the server rejects INTEGER literals for BIGINT params
and DECIMAL for DOUBLE — when an arg fails to match, wrap it:
``lit(5, 'BIGINT')``, ``lit(0.5, 'DECIMAL')``.

Example
-------
>>> import heavyai
>>> con = heavyai.connect(...)
>>> df = con.table_function('supported_ml_frameworks')
>>> df = con.table_function(
...     'kmeans', heavyai.cursor('pts', columns=['id', 'x', 'y']), 5)
>>> # any table function, incl. geo:
>>> df = con.table_function('tf_geo_rasterize',
...     heavyai.cursor('t', columns=['geom']), 256, 256)

The composed SQL is inspectable via ``con.table_function(name, *args,
dry_run=True)``.
"""

from __future__ import annotations

import re
import uuid

from .ml import _qident, _qstr

__all__ = ["cursor", "sql", "lit", "table_function", "run_sql_df"]


_SELECT_RE = re.compile(r"^\s*select\b", re.IGNORECASE)


class Cursor:
    """A ``CURSOR(...)`` argument to a table function.

    Parameters
    ----------
    data : str or pandas.DataFrame
        Table name, ``SELECT`` statement, or DataFrame (staged into a
        temp table for the call and dropped afterward).
    columns : list of str, optional
        Column list for a table name (``SELECT cols FROM t``) or
        staged DataFrame (defaults to the frame's own columns).
        Ignored for raw SELECT strings.
    """

    def __init__(self, data, columns=None):
        self.data = data
        self.columns = columns


class Sql:
    """A verbatim SQL fragment — no quoting or wrapping."""

    def __init__(self, expr):
        self.expr = expr


class Lit:
    """``CAST(value AS sql_type)`` — for params whose declared type
    rejects the bare literal's inferred type (BIGINT vs INTEGER,
    DOUBLE vs DECIMAL)."""

    def __init__(self, value, sql_type):
        self.value = value
        self.sql_type = sql_type


def cursor(data, columns=None):
    return Cursor(data, columns)


def sql(expr):
    return Sql(expr)


def lit(value, sql_type):
    return Lit(value, sql_type)


def run_sql_df(conn, sql):
    """Run ``sql`` and return a pandas DataFrame — Arrow
    (``select_ipc``) first, thrift row cursor as fallback (keeps the
    composer usable on stock pyheavydb clients and older servers).
    Query errors propagate immediately; the fallback only fires when
    the Arrow transport itself fails."""
    try:
        return conn.select_ipc(sql)
    except Exception as e:
        from heavydb import exceptions

        if isinstance(
            e,
            (
                exceptions.DatabaseError,
                exceptions.ProgrammingError,
                exceptions.InternalError,
                exceptions.IntegrityError,
                exceptions.DataError,
            ),
        ):
            raise
        cur = conn.execute(sql)
        cols = [
            d.name if hasattr(d, "name") else d[0] for d in cur.description
        ]
        import pandas as pd

        return pd.DataFrame(cur.fetchall(), columns=cols)


def _cursor_sql(c, conn):
    """Cursor -> (CURSOR(...) sql, staged_tmp_table_or_None)."""
    data, columns = c.data, c.columns
    if isinstance(data, str) and _SELECT_RE.match(data):
        return "CURSOR({})".format(data.rstrip().rstrip(";")), None
    if isinstance(data, str):
        cols = ", ".join(_qident(x) for x in columns) if columns else "*"
        return "CURSOR(SELECT {} FROM {})".format(cols, _qident(data)), None
    # DataFrame-like: stage into a temp table
    cols = list(columns) if columns else list(data.columns)
    tmp = "_tf_tmp_" + uuid.uuid4().hex[:10]
    conn.load_table(tmp, data, create="infer")
    return (
        "CURSOR(SELECT {} FROM {})".format(
            ", ".join(_qident(x) for x in cols), _qident(tmp)
        ),
        tmp,
    )


def _scalar(v):
    if isinstance(v, Sql):
        return v.expr
    if isinstance(v, Lit):
        inner = (
            _qstr(v.value) if isinstance(v.value, str) else _scalar(v.value)
        )
        return "CAST({} AS {})".format(inner, v.sql_type)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        # bare 0.5 parses as DECIMAL and DOUBLE params reject it
        return "CAST({} AS DOUBLE)".format(repr(v))
    if isinstance(v, str):
        return _qstr(v)
    if v is None:
        return "NULL"
    if isinstance(v, (list, tuple)):
        return "ARRAY[{}]".format(", ".join(_scalar(x) for x in v))
    raise TypeError(
        "cannot map {!r} onto a table-function argument — wrap it in "
        "heavyai.cursor()/sql()/lit()".format(v)
    )


def table_function(conn, name, *args, dry_run=False):
    """Compose and run ``SELECT * FROM TABLE(name(args...))``.

    Parameters
    ----------
    conn : heavyai.Connection
    name : str
        Table-function name (``kmeans``, ``tf_geo_rasterize``, ...).
    *args :
        Positional TF arguments — ``cursor()``/``sql()``/``lit()``
        wrappers or plain Python values (see module docstring).
    dry_run : bool
        Return the composed SQL instead of executing.

    Returns
    -------
    pandas.DataFrame, or str when ``dry_run=True``.

    DataFrames inside ``cursor()`` args are staged into a temp table
    and always dropped afterward.
    """
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        raise ValueError("invalid table-function name {!r}".format(name))
    tmp_tables = []
    parts = []
    for a in args:
        if isinstance(a, Cursor):
            csql, tmp = _cursor_sql(a, conn)
            if tmp:
                tmp_tables.append(tmp)
            parts.append(csql)
        else:
            parts.append(_scalar(a))
    stmt = "SELECT * FROM TABLE({}({}))".format(name, ", ".join(parts))
    if dry_run:
        for tmp in tmp_tables:
            _drop_tmp(conn, tmp)
        return stmt
    try:
        return run_sql_df(conn, stmt)
    finally:
        for tmp in tmp_tables:
            _drop_tmp(conn, tmp)


def _drop_tmp(conn, tmp):
    try:
        conn.execute("DROP TABLE {}".format(_qident(tmp)))
    except Exception:
        pass
