import json
from base64 import b64decode, b64encode

# Dict keys whose string value is a table reference. Covers
# dashboard.table, chart.dataSource/table, dim/measure.table,
# layer.dataSource, columnMetadata[].table, omnifilter table refs and
# the currentDataSource/primaryDataSource pointers.
_TABLE_KEYS = (
    "table",
    "dataSource",
    "currentDataSource",
    "primaryDataSource",
)

# Dict keys whose value is a list OF table-name strings (dggs.tables).
# Generic lists already get string-element remapping in _remap_node;
# this is informational for readers.
_TABLE_LIST_KEYS = ("tables", "dataSources_list")


def _normalize_remap(remap):
    """Normalize ``{old: {'name': new, 'title': t}}`` or plain
    ``{old: new}`` remaps into a flat ``{old: new}`` table map plus a
    ``{old: title}`` title map."""
    table_map = {}
    title_map = {}
    for old, d in (remap or {}).items():
        if isinstance(d, dict):
            new = d.get("name") or old
            if d.get("title"):
                title_map[old] = d["title"]
        else:
            new = d or old
        table_map[old] = new
    return table_map, title_map


def _remap_node(node, table_map):
    """Recursively remap table references inside a dashboard state doc.

    - ``{"table"|"dataSource"|"currentDataSource"|"primaryDataSource":
      <str>}`` string values are remapped (``{"table": {"name": x}}``
      dicts are NOT clobbered — the nested ``name`` is remapped
      instead, covering dataSelections).
    - ``dashboard.dataSources`` dict KEYS are table names — renamed
      while keeping their values.
    - list elements that are table-name strings are remapped
      (covers ``dggs.tables`` and other list-of-strings shapes).
    - everything else is recursed into (dims/measures column dicts,
      combo dataSelections, encoding blocks, joinDataSources, ...).
    """
    if isinstance(node, dict):
        for key in list(node.keys()):
            value = node[key]
            if key == "dataSources" and isinstance(value, dict):
                # dashboard.dataSources keys are table names — a
                # stale key crashes every chart at load
                for k in list(value.keys()):
                    if k in table_map:
                        value[table_map[k]] = value.pop(k)
            elif key == "charts" and isinstance(value, dict):
                # clone-cruft leaves phantom charts{} keys named after
                # the source table (dashboard_cruft.py) — rename so no
                # key still claims the old table
                for k in list(value.keys()):
                    if k in table_map:
                        value[table_map[k]] = value.pop(k)
            elif (
                key in _TABLE_KEYS
                and isinstance(value, str)
                and value in table_map
            ):
                node[key] = table_map[value]
            elif key == "table" and isinstance(value, dict):
                # combo-chart dataSelections carry
                # {"table": {"name": <table>}}
                nm = value.get("name")
                if isinstance(nm, str) and nm in table_map:
                    value["name"] = table_map[nm]
            _remap_node(value, table_map)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str) and v in table_map:
                node[i] = table_map[v]
            else:
                _remap_node(v, table_map)
    return node


def _apply_titles(tab, title_map):
    """Apply 'title' overrides to a tab's dashboard block (each remap
    entry may carry a title; last one wins, matching the legacy
    per-entry loop)."""
    if not title_map:
        return tab
    if isinstance(tab, dict) and isinstance(tab.get("dashboard"), dict):
        for title in title_map.values():
            tab["dashboard"]["title"] = title
    return tab


def _change_dashboard_sources(dashboard, remap):
    """
    Remap a dashboard to use a new table
    Parameters
    ----------
    dashboard: A dictionary containing the old dashboard state
    remap: A dictionary containing the new dashboard state to be mapped
    Returns
    -------
    dashboard: A base64 encoded json object containing the new dashboard state
    """
    table_map, title_map = _normalize_remap(remap)

    dm = json.loads(dashboard.dashboard_metadata or "{}")
    tlst = map(str.strip, dm.get('table', '').split(','))
    tlst = [table_map.get(t, t) for t in tlst if t]
    dm['table'] = ', '.join(tlst)

    # Load our dashboard state into a python dictionary
    ds = json.loads(b64decode(dashboard.dashboard_state).decode())

    # Generic walk over the whole doc — covers every ref shape inside
    # tabs AND top-level blocks that sit outside them (dggs.tables,
    # joinDataSources, ...)
    ds = _remap_node(ds, table_map)

    # Title overrides only apply to dashboard blocks — per-tab on a
    # 5.4 tabbed dashboard, top-level otherwise
    if ds.get('tabs', None):
        for tabname, tabdef in ds.get('tabs').items():
            ds['tabs'][tabname] = _apply_titles(tabdef, title_map)
    else:
        ds = _apply_titles(ds, title_map)

    # Convert our new dashboard state to a python object
    dashboard.dashboard_state = b64encode(json.dumps(ds).encode()).decode()
    dashboard.dashboard_metadata = json.dumps(dm)
    return dashboard


def _table_remap(tab, remap):
    # Backward-compatible wrapper: normalize the remap and delegate to
    # the generic structural walk.
    table_map, title_map = _normalize_remap(remap)
    return _apply_titles(_remap_node(tab, table_map), title_map)
