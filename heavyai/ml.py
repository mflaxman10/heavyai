"""Server-side machine learning over HeavyDB table functions.

HeavyDB ships a set of ``*_fit``/clustering/prediction SQL table functions
(oneDAL/oneAPI implementations, CPU). Models are named server-side objects
managed via ``SHOW MODELS`` / ``DROP MODEL``. This module exposes them as a
small scikit-learn-flavored API on ``Connection.ml``.

Example
-------
>>> con.ml.frameworks()
>>> labels = con.ml.kmeans('points', features=['x', 'y'], k=5)
>>> con.ml.fit('price_m', 'gbt', table='houses', label='price',
...            features=['sqft', 'beds'])
>>> preds = con.ml.predict('price_m', 'holdout', ['sqft', 'beds'],
...                        id_col='id')
>>> con.ml.drop_model('price_m')

Notes
-----
Model objects live in the server's in-memory model registry — they do not
survive a server restart. Fitting is a server-side operation over a CURSOR
of table columns: data never moves to the client. Passing a pandas
DataFrame as ``data`` stages it into a temporary table for the duration of
the call.
"""

import re
import uuid

__all__ = ["ML"]


_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SELECT_RE = re.compile(r"^\s*select\b", re.IGNORECASE)

# fit methods -> (udtf_name, [(param_name, default), ...]) in signature order
# after (model_name, cursor) and before (framework, metadata).
# UDTF args are type-checked strictly: BIGINT params reject INTEGER
# literals, DOUBLE rejects DECIMAL, BOOL needs a bare keyword. Each spec
# entry is (param_name, default, sql_type) with sql_type in
# {i32, i64, f64, bool, str}.
_GBT_PARAMS = [
    ("max_iterations", 50, "i64"),
    ("max_tree_depth", 6, "i64"),
    ("shrinkage", 0.3, "f64"),
    ("min_split_loss", 0.0, "f64"),
    ("lambda", 1.0, "f64"),
    ("obs_per_tree_fraction", 1.0, "f64"),
    ("features_per_node", 0, "i64"),
    ("min_obs_per_leaf_node", 5, "i64"),
    ("max_bins", 256, "i64"),
    ("min_bin_size", 5, "i64"),
]
_DT_PARAMS = [
    ("max_tree_depth", 0, "i64"),
    ("min_obs_per_leaf_node", 5, "i64"),
]
_RF_PARAMS = [
    ("num_trees", 10, "i64"),
    ("obs_per_tree_fraction", 1.0, "f64"),
    ("max_tree_depth", 0, "i64"),
    ("features_per_node", 0, "i64"),
    ("impurity_threshold", 0.0, "f64"),
    ("bootstrap", True, "bool"),
    ("min_obs_per_leaf_node", 5, "i64"),
    ("min_obs_per_split_node", 2, "i64"),
    ("min_weight_fraction_in_leaf_node", 0.0, "f64"),
    ("min_impurity_decrease_in_split_node", 0.0, "f64"),
    ("max_leaf_nodes", 0, "i64"),
    ("use_histogram", False, "bool"),
    ("var_importance_metric", "MDI", "str"),
]
_FIT_SPECS = {
    "linear": ("linear_reg_fit", []),
    "linear_reg": ("linear_reg_fit", []),
    "decision_tree": ("decision_tree_reg_fit", _DT_PARAMS),
    "decision_tree_reg": ("decision_tree_reg_fit", _DT_PARAMS),
    "gbt": ("gbt_reg_fit", _GBT_PARAMS),
    "gbt_reg": ("gbt_reg_fit", _GBT_PARAMS),
    "random_forest": ("random_forest_reg_fit", _RF_PARAMS),
    "random_forest_reg": ("random_forest_reg_fit", _RF_PARAMS),
}


def _qident(name):
    if not isinstance(name, str) or not name:
        raise ValueError(f"invalid identifier {name!r}")
    return '"' + name.replace('"', '""') + '"'


def _qlit(value, sql_type):
    if sql_type == "bool":
        return "true" if value else "false"
    if sql_type == "i32":
        return str(int(value))
    if sql_type == "i64":
        return "CAST({} AS BIGINT)".format(int(value))
    if sql_type in ("f64", "f32"):
        return "CAST({} AS DOUBLE)".format(float(value))
    return "'" + str(value).replace("'", "''") + "'"


def _qstr(s):
    return "'" + str(s).replace("'", "''") + "'"


class ML:
    """Server-side ML facade. Access via ``con.ml``."""

    def __init__(self, conn):
        self._conn = conn

    # -- plumbing ----------------------------------------------------------

    def _df(self, sql):
        """Run ``sql`` and return a pandas DataFrame.

        Prefers the Arrow path (``select_ipc``) and falls back to the
        thrift row cursor so this works on any server/client pair. Query
        errors (bad SQL, server-side exceptions) propagate immediately —
        the fallback only fires when the Arrow transport itself fails.
        """
        try:
            return self._conn.select_ipc(sql)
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
            cur = self._conn.execute(sql)
            cols = [
                d.name if hasattr(d, "name") else d[0] for d in cur.description
            ]
            import pandas as pd

            return pd.DataFrame(cur.fetchall(), columns=cols)

    def _cursor_cols(self, cols):
        return ", ".join(_qident(c) for c in cols)

    def _resolve_data(self, data, columns):
        """Return (cursor_sql, cleanup_table_or_None).

        ``data`` is a table name, a SELECT statement (wrapped as-is), or
        a pandas DataFrame (staged into a temp table).
        """
        if isinstance(data, str) and _SELECT_RE.match(data):
            return "CURSOR({})".format(data.rstrip().rstrip(";")), None
        if isinstance(data, str):
            return (
                "CURSOR(SELECT {} FROM {})".format(
                    self._cursor_cols(columns), _qident(data)
                ),
                None,
            )
        # DataFrame-like: stage into a temp table
        tmp = "_ml_tmp_" + uuid.uuid4().hex[:10]
        self._conn.load_table(tmp, data, create="infer")
        return (
            "CURSOR(SELECT {} FROM {})".format(
                self._cursor_cols(columns), _qident(tmp)
            ),
            tmp,
        )

    def _drop_tmp(self, tmp):
        if tmp:
            try:
                self._conn.execute("DROP TABLE {}".format(_qident(tmp)))
            except Exception:
                pass

    # -- introspection ------------------------------------------------------

    def frameworks(self):
        """Available ML frameworks: name, is_available, is_default."""
        return self._df("SELECT * FROM TABLE(supported_ml_frameworks())")

    def models(self):
        """Model names currently in the server-side registry."""
        return self._df("SHOW MODELS")

    def drop_model(self, name):
        """Remove a model from the server-side registry."""
        self._conn.execute("DROP MODEL {}".format(_qident(name)))

    def save(self, name, file_path):
        """Serialize model ``name`` to ``file_path`` on the server.

        The path is validated against the server's export whitelist
        (``--allowed-export-paths``, which includes the server data
        directory's ``export/`` folder by default). The blob format is
        self-describing (magic + model type + metadata + payload) and is
        intended for same-build restore — backend archives may not be
        stable across oneDAL releases.
        """
        return self._df(
            "SELECT * FROM TABLE(ml_model_save({}, {}))".format(
                _qstr(name), _qstr(file_path)
            )
        )

    def load_model(self, name, file_path):
        """Load a model file written by :meth:`save` into the registry.

        The path is validated against the server's import whitelist
        (``--allowed-import-paths``, which includes the server data
        directory's ``import/`` folder by default).
        """
        return self._df(
            "SELECT * FROM TABLE(ml_model_load({}, {}))".format(
                _qstr(name), _qstr(file_path)
            )
        )

    # -- clustering ---------------------------------------------------------

    def kmeans(
        self,
        data,
        features,
        k,
        id_col="rowid",
        max_iter=10,
        init="DEFAULT",
        framework="DEFAULT",
    ):
        """K-means cluster assignment.

        Returns a DataFrame of ``{<id_col>: ..., cluster_id: int}`` —
        join it back to the input table on the id column.
        """
        if k <= 0:
            raise ValueError("k must be positive")
        cursor, tmp = self._resolve_data(data, [id_col] + list(features))
        try:
            sql = (
                "SELECT * FROM "
                "TABLE(kmeans({cursor}, {k}, {it}, {init}, {fw}))"
            ).format(
                cursor=cursor,
                k=int(k),
                it=int(max_iter),
                init=_qstr(init),
                fw=_qstr(framework),
            )
            return self._df(sql)
        finally:
            self._drop_tmp(tmp)

    def dbscan(
        self,
        data,
        features,
        eps,
        min_samples,
        id_col="rowid",
        framework="DEFAULT",
    ):
        """DBSCAN cluster assignment (noise points get cluster_id -1).

        Returns a DataFrame of ``{<id_col>: ..., cluster_id: int}``.
        """
        cursor, tmp = self._resolve_data(data, [id_col] + list(features))
        try:
            sql = (
                "SELECT * FROM TABLE(dbscan({cursor}, {eps}, {min_obs}, {fw}))"
            ).format(
                cursor=cursor,
                eps=repr(float(eps)),
                min_obs=int(min_samples),
                fw=_qstr(framework),
            )
            return self._df(sql)
        finally:
            self._drop_tmp(tmp)

    # -- supervised ---------------------------------------------------------

    def fit(
        self,
        name,
        method,
        data,
        label=None,
        features=None,
        framework="DEFAULT",
        metadata="DEFAULT",
        **hyperparams,
    ):
        """Fit a regression model server-side under ``name``.

        ``method`` is one of 'linear', 'decision_tree', 'gbt',
        'random_forest' (suffix '_reg' optional). ``data`` is a table
        name, SELECT, or DataFrame. ``label`` is the target column;
        ``features`` the predictor columns.

        Remaining hyperparameters pass through by name — see ``_FIT_SPECS``
        for per-method kwargs and defaults (e.g. ``num_trees=100`` for
        random_forest, ``shrinkage=0.1`` for gbt). The gbt ``lambda``
        parameter is spelled ``l2`` here since ``lambda`` is a Python
        keyword.
        """
        if method not in _FIT_SPECS:
            raise ValueError(
                "unknown fit method {!r} — expected one of {}".format(
                    method, sorted(_FIT_SPECS)
                )
            )
        if not features:
            raise ValueError("features must be a non-empty column list")
        if label is None:
            raise ValueError("label (target column) is required")
        udtf, spec = _FIT_SPECS[method]
        if "l2" in hyperparams:
            hyperparams["lambda"] = hyperparams.pop("l2")
        unknown = set(hyperparams) - {p for p, _, _ in spec}
        if unknown:
            raise TypeError(
                "unknown hyperparameter(s) {} for method {!r} — "
                "valid: {}".format(
                    sorted(unknown), method, sorted(p for p, _, _ in spec)
                )
            )
        args = ", ".join(_qlit(hyperparams.get(p, d), t) for p, d, t in spec)
        cursor, tmp = self._resolve_data(data, [label] + list(features))
        try:
            sql = (
                "SELECT * FROM TABLE({fn}({name}, {cursor}{args}, {fw}, {md}))"
            ).format(
                fn=udtf,
                name=_qstr(name),
                cursor=cursor,
                args=", " + args if args else "",
                fw=_qstr(framework),
                md=_qstr(metadata),
            )
            return self._df(sql)
        finally:
            self._drop_tmp(tmp)

    def pca(
        self, name, data, features, framework="DEFAULT", metadata="DEFAULT"
    ):
        """Fit a PCA model server-side under ``name``."""
        if not features:
            raise ValueError("features must be a non-empty column list")
        cursor, tmp = self._resolve_data(data, list(features))
        try:
            sql = (
                "SELECT * FROM TABLE(pca_fit({name}, {cursor}, {fw}, {md}))"
            ).format(
                name=_qstr(name),
                cursor=cursor,
                fw=_qstr(framework),
                md=_qstr(metadata),
            )
            return self._df(sql)
        finally:
            self._drop_tmp(tmp)

    def predict(self, name, data, features, id_col="id", framework="DEFAULT"):
        """Apply fitted model ``name`` — returns ``{<id_col>, prediction}``."""
        if not features:
            raise ValueError("features must be a non-empty column list")
        cursor, tmp = self._resolve_data(data, [id_col] + list(features))
        try:
            sql = (
                "SELECT * FROM TABLE(ml_reg_predict({name}, {cursor}, {fw}))"
            ).format(name=_qstr(name), cursor=cursor, fw=_qstr(framework))
            return self._df(sql)
        finally:
            self._drop_tmp(tmp)

    def r2(self, name, data, label, features):
        """R^2 of fitted model ``name`` against ``label`` over ``data``."""
        cursor, tmp = self._resolve_data(data, [label] + list(features))
        try:
            sql = "SELECT * FROM TABLE(r2_score({name}, {cursor}))".format(
                name=_qstr(name), cursor=cursor
            )
            df = self._df(sql)
            return float(df.iloc[0, 0]) if len(df) else float("nan")
        finally:
            self._drop_tmp(tmp)

    # -- model inspection ---------------------------------------------------

    def coefs(self, name):
        """Coefficient table for a fitted linear model."""
        return self._df(
            "SELECT * FROM TABLE(linear_reg_coefs({}))".format(_qstr(name))
        )

    def var_importance(self, name):
        """Variable-importance table for a fitted random forest."""
        return self._df(
            "SELECT * FROM TABLE(random_forest_reg_var_importance({}))".format(
                _qstr(name)
            )
        )

    def trees(self, name):
        """Node table for a fitted decision tree / forest model."""
        return self._df(
            "SELECT * FROM TABLE(get_decision_trees({}))".format(_qstr(name))
        )
