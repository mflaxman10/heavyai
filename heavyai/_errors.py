"""Translate thrift errors into the DB-API exception hierarchy.

This module must always be importable, even in minimal environments
where heavydb or thrift is not installed — every optional import below
is guarded, and absent exception classes degrade to never-matching
isinstance tuples plus local DB-API stand-ins.
"""

import socket

# ---------------------------------------------------------------- imports
try:
    from heavydb.exceptions import (
        DatabaseError,
        OperationalError,
        ProgrammingError,
    )
except Exception:  # heavydb not installed — DB-API-shaped stand-ins

    class DatabaseError(Exception):
        pass

    class OperationalError(DatabaseError):
        pass

    class ProgrammingError(DatabaseError):
        pass


try:
    from heavydb.thrift.ttypes import TDBException
except Exception:
    TDBException = None

try:
    from thrift.transport.TTransport import TTransportException
except Exception:
    TTransportException = None

# isinstance requires a non-empty tuple (or None-check); empty tuple
# means "this environment has no such class, it can never match".
_TDB_EXC_TYPES = (TDBException,) if TDBException is not None else ()
_TT_EXC_TYPES = (
    (TTransportException,) if TTransportException is not None else ()
)

# Substrings in TDBException.error_msg that indicate the SQL itself was
# rejected (parse/planning errors) rather than a server-side failure.
# HeavyDB server messages look like "Exception: Parse failed: ..." or
# "Exception: Table not found 'x'".
_SQL_TERMS = (
    "syntax",
    "parse",
    "sql",
    "unexpected",
    "expected",
    "near '",
    "not found",
    "no such",
    "unknown column",
    "unknown table",
    "unknown database",
    "ambiguous",
)


# ---------------------------------------------------------------- helpers
def translate(exc):
    """Map `exc` to the closest DB-API exception.

    Returns the translated exception (or `exc` itself if unmapped);
    does not raise.
    """
    if _TT_EXC_TYPES and isinstance(exc, _TT_EXC_TYPES):
        return OperationalError(str(exc))

    if _TDB_EXC_TYPES and isinstance(exc, _TDB_EXC_TYPES):
        msg = getattr(exc, "error_msg", None) or str(exc)
        low = msg.lower()
        if any(term in low for term in _SQL_TERMS):
            return ProgrammingError(msg)
        return DatabaseError(msg)

    if isinstance(exc, (TimeoutError, socket.timeout)):
        return OperationalError(str(exc))

    return exc


def reraise(exc):
    """Raise ``translate(exc)`` chained from `exc`."""
    raise translate(exc) from exc


def call(fn, *a, **kw):
    """Run ``fn(*a, **kw)``, translating thrift errors on failure.

    For new call sites that want DB-API exceptions; existing code in
    connection.py keeps raw pass-through behavior.
    """
    try:
        return fn(*a, **kw)
    except Exception as exc:
        reraise(exc)
