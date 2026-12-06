"""Immerse chart-dict builders — construct valid ``charts[id]`` state
entries for the non-deprecated chart types, so a dashboard can be
built programmatically instead of cloned from a hand-made template.

Every emitted dict satisfies ``state.chart_errors`` — the slot shapes,
deprecated-type avoidances, and required companion fields were each
learned from a verified Immerse crash (see ``state.py`` docstrings).

Builders return plain dicts; ``Dashboards.quick()`` assembles them
into a state document. Pass ``conn=`` to resolve real SQL types from
the catalog (recommended — rastermap x/y slots are type-checked); the
defaults guess DOUBLE/STR.

Example
-------
>>> from heavyai.immerse import chart, layout
>>> charts = [
...     chart.rastermap(con, 'sensors', x='lon', y='lat', color='temp'),
...     chart.histogram(con, 'sensors', 'temp', bins=30),
...     chart.row(con, 'sensors', 'region'),
... ]
>>> dash = con.dashboards.quick('sensors', charts=charts,
...                             layout=layout.map_plus_sidebar(3))
"""

from __future__ import annotations

import secrets


def _lid():
    """nanoid-shaped layer/selection id (opaque string)."""
    return secrets.token_urlsafe(16)


# Palettes observed in UI-saved dashboards. `palette=` accepts a key
# here or a list of hex strings.
_PALETTES = {
    "mapD": {
        "type": "ordinal",
        "key": "mapD",
        "val": [
            "#22A7F0",
            "#3ad6cd",
            "#d4e666",
            "#98dd52",
            "#fda61e",
            "#ff5c5c",
            "#d5095e",
            "#9053ff",
            "#4373ff",
            "#00a8fe",
        ],
    },
    "mapDScale": {
        "type": "quantitative",
        "key": "mapDScale",
        "val": [
            "#115f9a",
            "#1984c5",
            "#22a7f0",
            "#48b5c4",
            "#76c68f",
            "#a6d75b",
            "#c9e52f",
            "#d0ee11",
            "#d0f400",
        ],
    },
    "Set2": {
        "type": "ordinal",
        "key": "Set2",
        "val": [
            "#66c2a5",
            "#fc8d62",
            "#8da0cb",
            "#e78ac3",
            "#a6d854",
            "#ffd92f",
            "#e5c494",
            "#b3b3b3",
        ],
    },
}

_FILTER_TYPES = {
    "FLOAT": "FLOAT",
    "DOUBLE": "FLOAT",
    "DECIMAL": "FLOAT",
    "NUMERIC": "FLOAT",
    "SMALLINT": "INT",
    "TINYINT": "INT",
    "INT": "INT",
    "BIGINT": "INT",
    "DATE": "TIME",
    "TIME": "TIME",
    "TIMESTAMP": "TIME",
}

_AGGS = {
    "avg": "Avg",
    "average": "Avg",
    "mean": "Avg",
    "sum": "Sum",
    "count": "Count",
    "min": "Min",
    "max": "Max",
}


def _type_resolver(conn):
    """conn -> types(table) -> {col: SQL_TYPE}. Catalog failure yields
    {} — callers fall back to type defaults."""
    if conn is None:
        return lambda table: {}
    try:
        from heavydb.common.ttypes import TDatumType

        names = TDatumType._VALUES_TO_NAMES
    except Exception:
        names = {}
    out = {}

    def types(table):
        if table not in out:
            try:
                det = conn.get_table_details(table)
                out[table] = {
                    c.col_name: names.get(c.col_type.type, "STR")
                    for c in (det.row_desc or [])
                }
            except Exception:
                out[table] = {}
        return out[table]

    return types


def _colmeta(table, name, ctype=None, label=None):
    """The column-metadata object Immerse embeds in combo dims/measures
    and rastermap slots (matches UI-saved dashboards)."""
    m = {
        "table": table,
        "type": ctype or "DOUBLE",
        "precision": 0,
        "is_array": False,
        "is_dict": False,
        "is_join": False,
        "name_is_ambiguous": False,
        "label": label or name,
        "value": name,
    }
    ft = _FILTER_TYPES.get(str(ctype or "").upper())
    if ft:
        m["filterType"] = ft
    return m


def _dimmeta(table, name, ctype=None, label=None):
    """Dimension object for dc row/table charts (UI-emitted shape)."""
    return {
        "isRequired": False,
        "isError": False,
        "inactive": False,
        "table": table,
        "column": name,
        "type": ctype or "STR",
        "precision": 0,
        "is_array": False,
        "is_dict": False,
        "name_is_ambiguous": False,
        "label": label or name,
        "value": name,
        "custom": False,
        "axisLabel": None,
        "max_val": None,
        "min_val": None,
        "maxBinSize": None,
        "currentHighValue": None,
        "currentLowValue": None,
        "autobin": False,
        "numOfBins": None,
        "isBinned": False,
        "isBinnable": True,
        "name": name,
        "is_join": False,
    }


def _measuremeta(table, value, agg, ctype=None, label=None):
    """Measure object for dc row/table/number charts."""
    return {
        "inactive": False,
        "name": "val",
        "label": label or (value if value != "*" else "count"),
        "value": value,
        "type": ctype or ("SMALLINT" if value == "*" else "DOUBLE"),
        "custom": False,
        "axisLabel": None,
        "minMax": None,
        "categories": None,
        "colorType": "quantitative",
        "aggType": agg,
        "originIndex": 0,
        "isRequired": False,
        "isError": False,
        "table": table,
    }


def _ds_stub(layer_id):
    """The dataSelections stub every chart carries — UI puts real
    config in chart-level dims/measures (dc types) or in a richer
    dataSelections entry (vega-combo); this stub keeps the
    layer<->selection positional join intact."""
    return {
        "layerId": layer_id,
        "table": None,
        "dimensions": {"xAxis": [], "color": None},
        "measures": {"size": [], "color": None},
    }


def _common(ctype, title, data_source, layer_id):
    """Boilerplate shared by every UI-saved chart dict. Field-for-field
    with the exemplar set; Immerse reads several of these unguarded."""
    return {
        "type": ctype,
        "title": title or "",
        "dataSource": data_source,
        "dataSelections": [_ds_stub(layer_id)],
        "selectedLayerId": layer_id,
        "autoSize": True,
        "areFiltersInverse": False,
        "cap": 12,
        "renderArea": False,
        "color": dict(_PALETTES["mapD"]),
        "colorDomain": None,
        "colorRamps": [],
        "fullColorHashing": True,
        "elasticX": True,
        "elasticY": True,
        "filters": [],
        "geoJson": None,
        "rangeChartEnabled": False,
        "rangeFilter": [],
        "savedColors": {},
        "sortColumn": None,
        "renderTableBorders": "none",
        "ticks": 3,
        "showOther": False,
        "rasterShowOther": False,
        "showNullDimensions": True,
        "markTypes": [],
        "multiSources": {},
        "legendCollapsed": False,
        "showAbsoluteValues": True,
        "showPercentValues": False,
        "showPercentValuesInPopup": True,
        "showAllOthers": True,
        "linkedZoomEnabled": False,
        "quickFiltersExpanded": True,
        "popupEnabled": True,
        "hoverSelectedColumns": [],
        "active": True,
        "numberOfGroups": 500,
        "copyNumber": 0,
        "version": 1,
        "layersLegendPinned": False,
        "collapsedLegendLayers": {},
        "densityAccumulatorEnabled": True,
        "timeLagSettings": None,
        "violinDistributionPrecision": 80,
        "outliersEnabled": False,
        "data": None,
        "isNotDc": None,
    }


def _palette(p, quantitative=True):
    """palette= -> Immerse color object. Accepts a _PALETTES key or a
    list of hex strings."""
    if p is None:
        p = "mapDScale" if quantitative else "Set2"
    if isinstance(p, str):
        pal = _PALETTES.get(p)
        if pal is None:
            raise ValueError(
                "unknown palette %r — known: %s, or pass a hex list"
                % (p, sorted(_PALETTES))
            )
        return dict(pal)
    if isinstance(p, (list, tuple)) and p:
        key = "mapDScale" if quantitative else "Set2"
        return {
            "type": _PALETTES[key]["type"],
            "key": key,
            "val": list(p),
        }
    if isinstance(p, dict):
        return dict(p)
    raise ValueError("palette must be a name, hex list, or color dict")


def _parse_measure(spec, table, types):
    """'count(*)' / 'avg(col)' / 'col' -> combo size-measure dict."""
    spec = spec.strip()
    mark_settings = {
        "markType": "bar",
        "lineStyle": "solid",
        "axis": "primary",
        "markColor": "#27aeef",
    }
    if spec.lower() in ("count(*)", "count", "*"):
        return {
            "type": "count",
            "table": table,
            "markSettings": dict(mark_settings),
        }
    import re

    m = re.match(r"(\w+)\((\w+)\)\s*$", spec)
    if m:
        agg, col = m.group(1), m.group(2)
        agg = _AGGS.get(agg.lower(), agg.capitalize())
    else:
        agg, col = "Avg", spec
    return {
        "type": "column_aggregate",
        "table": table,
        "column": _colmeta(table, col, types.get(col)),
        "aggregate": agg,
        "markSettings": dict(mark_settings),
    }


def vega_combo(
    conn,
    table,
    x,
    y="count(*)",
    *,
    mark="bar",
    color=None,
    bins=None,
    topn=None,
    title=None,
    mark_color="#27aeef",
    axis="primary",
    line_style="solid",
    min=None,
    max=None,
):
    """Build a ``vega-combo`` chart — the non-deprecated bar/line/area
    family (histogram = binned x + count measure).

    Parameters
    ----------
    conn : heavyai.Connection or None
        For column-type resolution; pass None to guess.
    table : str
    x : str
        x-axis column.
    y : str or list of str
        Measure specs: ``'count(*)'``, ``'avg(col)'``, ``'sum(col)'``,
        or a bare column name (defaults to avg). A list yields
        multi-measure series (mutually exclusive with ``color``).
    mark : 'bar' | 'line' | 'area'
    color : str, optional
        Group-by (series) column — mutually exclusive with multi ``y``.
    bins : int, optional
        Bin the x axis (binned_numeric); required for histograms.
    topn : int, optional
        Top-N per series when ``color`` is set.
    min, max : float, optional
        Manual bin range (``binSettings.manualMin/Max``) — set when the
        column carries non-finite values that break auto min/max.

    Returns
    -------
    dict — a ``charts[id]`` state entry.
    """
    if mark not in ("bar", "line", "area"):
        raise ValueError("mark must be 'bar', 'line', or 'area'")
    types = _type_resolver(conn)(table)
    layer_id = _lid()
    ys = [y] if isinstance(y, str) else list(y)
    size = []
    for spec in ys:
        m = _parse_measure(spec, table, types)
        m["markSettings"].update(
            {"markType": mark, "axis": axis, "lineStyle": line_style}
        )
        if mark_color:
            m["markSettings"]["markColor"] = mark_color
        size.append(m)
    dims = {
        "xAxis": [
            {
                "type": "column",
                "table": table,
                "column": _colmeta(table, x, types.get(x)),
            }
        ],
        "color": (
            {
                "type": "column",
                "table": table,
                "column": _colmeta(table, color, types.get(color)),
            }
            if color
            else None
        ),
    }
    sel = {
        "layerId": layer_id,
        "table": {"name": table},
        "dimensions": dims,
        "measures": {"size": size, "color": None},
        "measureTopNOptions": {
            "n": topn,
            "sort": "DESC",
            "showAllOthersInLegend": False,
            "allowNullKeys": True,
            "defaultDeterministicColoring": True,
        },
    }
    if color:
        # required by the chart editor when a group-by dim is present
        sel["topNoptions"] = {
            "allOthers": {
                "key": "others0",
                "color": "#888888",
                "disabled": False,
                "isAllOther": True,
            },
            "n": 5,
            "measure": {"type": "count", "table": table},
            "sort": "DESC",
            "showAllOthersInLegend": False,
            "allowNullKeys": True,
            "defaultDeterministicColoring": True,
            "palette": {"key": "Set2", "name": "Set2", "type": "ordinal"},
        }
    ch = _common("vega-combo", title, table, layer_id)
    ch.update(
        {
            "dataSelections": [sel],
            "selectedLayerId": layer_id,
            # chart-level dims/measures stay [{}] stubs on vega-combo —
            # real config lives in dataSelections
            "dimensions": [{}],
            "measures": [{}],
            "binSettings": {
                "dimensionType": "binned_numeric" if bins else None,
                "manualMin": min,
                "manualMax": max,
                "numOfBins": bins,
                "format": None,
            },
            "presentation": {
                "orientation": "column",
                "gridEnabled": True,
                "barValuesEnabled": True,
                "baseDimensionAxis": {
                    "groupingMode": "grouped",
                    "lineAreaEnabled": False,
                },
                "sizeMeasurePrimaryAxis": {
                    "cumulativeDistributionEnabled": False,
                    "percentageDistributionEnabled": False,
                    "format": "custom-basic",
                    "scaleType": "linear",
                },
                "sizeMeasureSecondaryAxis": {
                    "cumulativeDistributionEnabled": False,
                    "percentageDistributionEnabled": False,
                    "format": "custom-basic",
                },
            },
            "vegaSortColumn": {
                "col": {"name": "dimension0"},
                "index": 0,
                "order": "asc",
            },
            "isNotDc": True,  # client-side vega path, not render_vega
            "version": 1,
        }
    )
    return ch


def histogram(
    conn, table, column, *, bins=12, measure="count(*)", title=None, **kw
):
    """Distribution of ``column`` — vega-combo with a binned x axis
    (the legacy ``histogram`` chart type is deprecated)."""
    return vega_combo(
        conn,
        table,
        column,
        measure,
        mark="bar",
        bins=bins,
        title=title or f"{column} distribution",
        **kw,
    )


def bar(conn, table, x, y="count(*)", *, title=None, **kw):
    """Vertical bar chart — vega-combo markType 'bar' (the legacy
    ``bar`` chart type is deprecated; for horizontal bars see
    ``row()``)."""
    return vega_combo(conn, table, x, y, mark="bar", title=title, **kw)


def line(conn, table, x, y="count(*)", *, title=None, **kw):
    """Line chart — vega-combo markType 'line' (the legacy ``line``
    chart type is deprecated)."""
    return vega_combo(conn, table, x, y, mark="line", title=title, **kw)


def row(
    conn,
    table,
    dimension,
    *,
    measure="*",
    agg="Count",
    title=None,
    sort="key0",
    order="asc",
    limit=None,
):
    """dc ``row`` chart — horizontal categorical bars, click-to-filter.

    ``measure='*'`` counts rows; a column name aggregates with ``agg``
    ('Avg'/'Sum'/'Min'/'Max'). ``sort`` is the SQL alias to sort by:
    'key0' (the dimension) or 'val' (the measure).
    """
    types = _type_resolver(conn)(table)
    layer_id = _lid()
    ch = _common("row", title, table, layer_id)
    if measure != "*":
        agg = _AGGS.get(str(agg).lower(), agg)
    ch.update(
        {
            # two dim slots required — mapToProps reads dimensions[1]
            "dimensions": [
                _dimmeta(table, dimension, types.get(dimension)),
                {},
            ],
            "measures": [
                _measuremeta(table, measure, agg, types.get(measure))
            ],
            "sortColumn": (
                {"col": {"name": sort}, "index": 0, "order": order}
                if sort
                else None
            ),
        }
    )
    if limit:
        ch["cap"] = limit
    return ch


def number(conn, table, column, *, agg="Avg", title=None):
    """KPI number card — one aggregate over ``column``."""
    types = _type_resolver(conn)(table)
    layer_id = _lid()
    agg = _AGGS.get(str(agg).lower(), agg)
    ch = _common("number", title or f"{agg} {column}", table, layer_id)
    ch.update(
        {
            "dimensions": [],
            "measures": [_measuremeta(table, column, agg, types.get(column))],
        }
    )
    return ch


def table(conn, table, columns, *, measures=None, title=None, sort=None):
    """Grid ``table`` chart. ``columns`` are row dimensions (aliased
    key0..N in the emitted SQL); ``measures`` are aggregate columns
    like ``'avg(x)'`` (aliased col0..N). ``sort`` accepts 'keyN'/'colN'.
    """
    types = _type_resolver(conn)(table)
    layer_id = _lid()
    ch = _common("table", title, table, layer_id)
    dims = [_dimmeta(table, c, types.get(c)) for c in columns]
    ms = []
    for spec in measures or []:
        m = _parse_measure(spec, table, types)
        if m["type"] == "count":
            ms.append(_measuremeta(table, "*", "Count"))
        else:
            col = m["column"]["value"]
            ms.append(_measuremeta(table, col, m["aggregate"], types.get(col)))
    ch.update(
        {
            "dimensions": dims,
            "measures": ms,
            "sortColumn": (
                {"col": {"name": sort}, "index": 0, "order": "asc"}
                if sort
                else None
            ),
        }
    )
    return ch


def text(html, *, title=None):
    """``text2`` rich-text/HTML panel — titles, captions, legends."""
    layer_id = _lid()
    ch = _common("text2", title or "", None, layer_id)
    ch.update(
        {
            "text": html,
            "content": None,
            "dimensions": [],
            "measures": [],
        }
    )
    return ch


def rastermap(
    conn,
    table,
    *,
    x,
    y,
    color=None,
    agg="Avg",
    title=None,
    zoom=None,
    center=None,
    bounds=None,
    palette=None,
    basemap="current",
    layers=None,
    current_layer=None,
):
    """``rastermap`` chart — server-rendered point/raster map.

    Parameters
    ----------
    conn : heavyai.Connection or None
    table : str
    x, y : str
        Longitude/latitude columns (DOUBLE/FLOAT/DECIMAL) — or a POINT
        column name for ``x`` (y is then ignored by the renderer, pass
        the same column). Type-resolved via ``conn``; defaults DOUBLE.
    color : str, optional
        Numeric column driving the fill scale. Omit for the default
        (single-color) fill.
    zoom, center, bounds :
        ``mapZoomCenter`` — ``center=(lon, lat)``,
        ``bounds=(lon_min, lat_min, lon_max, lat_max)``. Defaults cover
        the world; the chart refits on data anyway.
    palette : str or list
        _PALETTES key or hex list; default 'mapDScale'.
    layers : list of dict, optional
        Extra layers (pointmap/choropleth/...) to stack under the main
        rastermap layer — pass through verbatim.
    current_layer : int or 'master', optional
        Default 0 (the primary layer); 'master' combines all layers.
    """
    types = _type_resolver(conn)(table)

    def slot(name, col, ctype=None, is_color=False):
        if col is None:
            # empty color slot = native/default fill; only an error
            # state would fail the layer
            return {
                "name": "color",
                "value": None,
                "isError": False,
                "inactive": False,
                "isRequired": True,
            }
        m = _colmeta(table, col, ctype)
        m.update(
            {
                "name": name,
                "inactive": False,
                "isRequired": True,
                "isError": False,
                "custom": False,
                "axisLabel": None,
                "loading": False,
                "aggType": agg,
                "minMax": None,
                "initMinMax": None,
            }
        )
        if is_color:
            m.update({"hideOther": True, "colorType": "quantitative"})
        return m

    measures = [
        slot("x", x, types.get(x)),
        slot("y", y, types.get(y)),
        slot("color", color, types.get(color) if color else None, True),
    ]
    dims = [
        {
            "inactive": False,
            "name": None,
            "isBinned": False,
            "isBinnable": False,
            "isRequired": False,
            "isError": False,
        }
    ]
    pal = _palette(palette)
    layer = {
        "type": "rastermap",
        "measures": [dict(s) for s in measures],
        "dimensions": [dict(d) for d in dims],
        "color": dict(pal),
        "dataSource": table,
        "geoJoin": {},
        "popupEnabled": False,
        "rasterShowOther": False,
        "active": True,
        "fullColorHashing": True,
        "postFilters": [],
        "rasterLayerId": _lid(),
    }
    layer_id = _lid()
    ch = _common("rastermap", title, table, layer_id)
    if bounds is not None:
        lon0, lat0, lon1, lat1 = bounds
        c = {"lng": (lon0 + lon1) / 2, "lat": (lat0 + lat1) / 2}
        b = {"lonMin": lon0, "lonMax": lon1, "latMin": lat0, "latMax": lat1}
    else:
        c = {"lng": 0, "lat": 0}
        b = {"lonMin": -180, "lonMax": 180, "latMin": -85, "latMax": 85}
    ch.update(
        {
            "measures": measures,
            "dimensions": dims,
            "layers": [layer] + list(layers or []),
            "currentLayer": 0 if current_layer is None else current_layer,
            "mapZoomCenter": {
                "zoom": 2 if zoom is None else zoom,
                "center": (
                    {"lng": center[0], "lat": center[1]} if center else c
                ),
                "bounds": b,
            },
            "basemap": {"label": basemap, "value": basemap},
            "color": pal,
        }
    )
    return ch
