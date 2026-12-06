"""Shared helpers for the heavyai examples course.

Every notebook opens with::

    from common import connect
    con = connect()

``connect()`` reads ``HEAVYDB_HOST`` / ``HEAVYDB_PORT`` /
``HEAVYDB_USER`` / ``HEAVYDB_PASSWORD`` / ``HEAVYDB_DB`` env vars
(defaults suit a local heavydb). Capability probes gate notebooks on
features that need specific server builds/flags.
"""

import os

import heavyai

TABLE_SENSORS = "examples_sensors"
TABLE_ZONES = "examples_zones"


def connect(**overrides):
    """Open a heavyai connection from HEAVYDB_* env vars.

    Defaults: localhost:6274 / admin / HyperInteractive / heavyai.
    Any kwarg overrides its env var.
    """
    return heavyai.connect(
        user=overrides.get("user", os.environ.get("HEAVYDB_USER", "admin")),
        password=overrides.get(
            "password", os.environ.get("HEAVYDB_PASSWORD", "HyperInteractive")
        ),
        host=overrides.get("host", os.environ.get("HEAVYDB_HOST", "localhost")),
        port=int(
            overrides.get("port", os.environ.get("HEAVYDB_PORT", "6274"))
        ),
        dbname=overrides.get(
            "dbname", os.environ.get("HEAVYDB_DB", "heavyai")
        ),
    )


def has_ml(con):
    """Server build has ML table functions (oneDAL/oneAPI)."""
    try:
        con.table_function("supported_ml_frameworks")
        return True
    except Exception:
        return False


def has_model_files(con):
    """Server build has ml_model_save/ml_model_load (persistence)."""
    try:
        con.table_function(
            "ml_model_save", "__no_such_model__", "/tmp/_probe"
        )
        return True
    except Exception as e:
        # function exists -> the error is about the model name, not the
        # missing signature
        return "No match found for function signature" not in str(e)


def has_udfs(con):
    """Server accepts runtime UDF registration."""
    try:
        con.register_runtime_udfs()
        return True
    except Exception:
        return False


def drop_quiet(con, name):
    try:
        con.execute('DROP TABLE "{}"'.format(name))
    except Exception:
        pass
