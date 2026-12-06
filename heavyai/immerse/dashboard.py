"""First-class Immerse dashboard objects over the thrift API.

`Dashboard` wraps a ``TDashboard`` row with decoded state/metadata
access, mutation helpers, sharing, export and link creation.
`Dashboards` is the bound manager returned by ``Connection.dashboards``;
it lists, fetches, creates, imports and instantiates dashboards.

All persistence goes through ``conn._client`` thrift calls — the same
operations the REST service performs, with the same state-contract
enforcement (see ``heavyai.immerse.state``).
"""

from __future__ import annotations

import json
import re

from .state import (
    decode_wire_state,
    encode_wire_state,
    enforce_state_contract,
    validate_state_doc,
)


def _looks_like_json(s):
    try:
        json.loads(s)
        return True
    except Exception:
        return False


def _to_wire_state(state):
    """Normalize a dict-or-wire-string state to the wire (base64) form."""
    if state is None:
        return ""
    if isinstance(state, dict):
        return encode_wire_state(state)
    return state


def _to_wire_metadata(metadata):
    """Normalize a dict-or-JSON-string metadata to the wire (JSON) form."""
    if metadata is None:
        return ""
    if isinstance(metadata, dict):
        return json.dumps(metadata)
    return metadata


def _dashboard_permissions(permissions):
    """Build a ``TDashboardPermissions`` from a plain dict.

    Accepts either thrift field spellings (``view_``) or the plain
    REST spellings (``view``) — keys that already match a thrift
    field are passed through, ``foo`` -> ``foo_`` when the field exists.
    """
    from heavydb.thrift.ttypes import TDashboardPermissions

    fields = {
        f[2]
        for f in getattr(TDashboardPermissions, "thrift_spec", ()) or ()
        if f
    }
    kwargs = {}
    for k, v in (permissions or {}).items():
        if k in fields:
            kwargs[k] = v
        elif fields and (k + "_") in fields:
            kwargs[k + "_"] = v
        else:
            kwargs[k] = v
    return TDashboardPermissions(**kwargs)


def validate(state, metadata="", get_tables=None, get_table_details=None):
    """Validate a dashboard state doc — module-level convenience wrapper
    around ``heavyai.immerse.state.validate_state_doc``.

    Parameters
    ----------
    state : str or dict
        Wire (base64/JSON) state string or decoded state document.
    metadata : str, optional
        dashboard_metadata JSON string.
    get_tables, get_table_details : callable, optional
        Catalog probes for referential checks.

    Returns
    -------
    result : dict
        ``{"valid", "errors", "warnings", "inventory"}``
    """
    return validate_state_doc(
        state,
        metadata=metadata,
        get_tables=get_tables,
        get_table_details=get_table_details,
    )


class Dashboard:
    """Object handle for one Immerse dashboard.

    Wraps a ``Connection`` and its ``TDashboard``; field accessors
    (``id``, ``name``, ``owner``, ``image_hash``) always read the
    current ``_tdashboard``, so ``refresh()`` is reflected immediately.

    Parameters
    ----------
    conn : heavyai.Connection
    tdashboard : TDashboard
        Thrift dashboard object, e.g. from ``conn.get_dashboard``.

    Examples
    --------
    >>> dash = con.dashboards.get(123)
    >>> dash.name
    'revenue overview'
    >>> dash.state['tabs'].keys()
    dict_keys(['-jqqbT'])
    """

    def __init__(self, conn, tdashboard):
        self._conn = conn
        self._tdashboard = tdashboard

    def __repr__(self):
        return "<Dashboard id={} name='{}'>".format(
            getattr(self._tdashboard, "dashboard_id", None),
            getattr(self._tdashboard, "dashboard_name", ""),
        )

    @property
    def id(self):
        """The dashboard id."""
        return self._tdashboard.dashboard_id

    @property
    def name(self):
        """The dashboard name."""
        return self._tdashboard.dashboard_name

    @property
    def owner(self):
        """The dashboard owner."""
        return self._tdashboard.dashboard_owner

    @property
    def image_hash(self):
        """The dashboard preview image hash."""
        return self._tdashboard.image_hash

    @property
    def state_wire(self):
        """The raw ``dashboard_state`` string (base64 or raw JSON)."""
        return self._tdashboard.dashboard_state or ""

    @property
    def metadata_wire(self):
        """The raw ``dashboard_metadata`` JSON string."""
        return self._tdashboard.dashboard_metadata or ""

    @property
    def state(self):
        """The decoded dashboard state document.

        Returns
        -------
        state : dict

        Raises
        ------
        ValueError
            If ``dashboard_state`` is neither base64 JSON nor raw JSON.
        """
        doc, err = decode_wire_state(self.state_wire)
        if err or doc is None:
            raise ValueError(
                "dashboard {} has undecodable state: {}".format(self.id, err)
            )
        return doc

    @property
    def metadata(self):
        """The decoded dashboard metadata dict (``{}`` when unset or
        unparseable)."""
        try:
            return json.loads(self.metadata_wire) or {}
        except Exception:
            return {}

    def refresh(self):
        """Re-fetch this dashboard from the server, updating the
        underlying ``TDashboard`` in place.

        Returns
        -------
        self : Dashboard
        """
        self._tdashboard = self._conn.get_dashboard(self.id)
        return self

    def set_state(self, doc, fix=False):
        """Replace the in-memory state after enforcing the Immerse
        state contract. Call ``save()`` to persist.

        Parameters
        ----------
        doc : dict or str
            State document (dict) or wire string.
        fix : bool, default False
            Repair omission-type fields before validating.

        Returns
        -------
        repairs : list
            Paths changed by the state-contract enforcement.
        """
        wire, repairs = enforce_state_contract(_to_wire_state(doc), fix)
        self._tdashboard.dashboard_state = wire
        return repairs

    def set_metadata(self, doc):
        """Replace the in-memory metadata (dict or JSON string). Call
        ``save()`` to persist."""
        self._tdashboard.dashboard_metadata = _to_wire_metadata(doc)

    def save(self):
        """Persist the current ``_tdashboard`` fields via
        ``replace_dashboard``, then refresh from the server.

        Returns
        -------
        self : Dashboard
        """
        self._conn._client.replace_dashboard(
            self._conn._session,
            self.id,
            self._tdashboard.dashboard_name,
            self._tdashboard.dashboard_owner,
            self._tdashboard.dashboard_state,
            self._tdashboard.image_hash,
            self._tdashboard.dashboard_metadata,
        )
        return self.refresh()

    def replace(
        self, name=None, state=None, metadata=None, image_hash=None, fix=False
    ):
        """PUT parity: overwrite this dashboard's fields, keeping the
        current value for any argument left as ``None``.

        Parameters
        ----------
        name : str, optional
        state : dict or str, optional
            Enforced against the Immerse state contract before storing.
        metadata : dict or str, optional
        image_hash : str, optional
        fix : bool, default False
            Repair omission-type state fields before validating.

        Returns
        -------
        result : dict
            ``{"updated": id}`` plus ``repaired``/``warnings`` lists
            when applicable.
        """
        repairs = []
        new_state = self._tdashboard.dashboard_state
        if state is not None:
            new_state, repairs = enforce_state_contract(
                _to_wire_state(state), fix
            )
        self._conn._client.replace_dashboard(
            self._conn._session,
            self.id,
            name if name is not None else self._tdashboard.dashboard_name,
            self._tdashboard.dashboard_owner,
            new_state,
            (
                image_hash
                if image_hash is not None
                else self._tdashboard.image_hash
            ),
            (
                _to_wire_metadata(metadata)
                if metadata is not None
                else self._tdashboard.dashboard_metadata
            ),
        )
        self.refresh()
        out = {"updated": self.id}
        if repairs:
            out["repaired"] = repairs
        if state is not None:
            warnings = self._warnings_for(new_state)
            if warnings:
                out["warnings"] = warnings
        return out

    def _warnings_for(self, state):
        """Post-write lint of a just-stored state: referential +
        semantic warnings. Best-effort — catalog failures degrade to
        an empty list."""
        doc, err = decode_wire_state(state)
        if err or not isinstance(doc, dict) or "tabs" not in doc:
            return []
        try:
            res = validate_state_doc(
                state,
                metadata=self.metadata_wire,
                get_tables=getattr(self._conn, "get_tables", None),
                get_table_details=getattr(
                    self._conn, "get_table_details", None
                ),
            )
        except Exception:
            return []
        return res.get("warnings") or []

    def delete(self):
        """Delete this dashboard.

        Returns
        -------
        result : dict
            ``{"deleted": id}``
        """
        self._conn._client.delete_dashboard(self._conn._session, self.id)
        return {"deleted": self.id}

    def duplicate(self, new_name=None, source_remap=None):
        """Duplicate this dashboard, returning a ``Dashboard`` handle
        for the copy.

        Parameters
        ----------
        new_name : str, optional
            Defaults to ``'<name> (Copy)'`` server-side.
        source_remap : dict, optional
            Table remapping — ``{old: {'name': new}}`` or the plain
            ``{old: new}`` form.

        Returns
        -------
        dash : Dashboard
        """
        new_id = self._conn.duplicate_dashboard(
            self.id, new_name, source_remap
        )
        return Dashboard(self._conn, self._conn.get_dashboard(new_id))

    def share(self, groups, objects, permissions, grant_role=None):
        """Share this dashboard with groups for the given dashboard
        objects.

        Parameters
        ----------
        groups : list of str
        objects : list of str
            Dashboard object ids the permission applies to.
        permissions : dict
            ``TDashboardPermissions`` kwargs — either thrift field
            names (``view_``, ``edit_``, ``create_``, ``delete_``) or
            the plain REST spellings (``view``, ``edit``, ...).
        grant_role : str, optional
            Passed through on pyheavydb versions whose thrift
            ``share_dashboard`` takes a 6th ``grant_role`` argument
            (auto-detected; defaults to ``False``).

        Returns
        -------
        result : dict
            ``{"shared": id, "groups": groups}``

        Examples
        --------
        >>> dash.share(groups=['analysts'], objects=['map'],
        ...            permissions={'view': True})
        """
        perms = _dashboard_permissions(permissions)
        client = self._conn._client
        import inspect

        if (
            "grant_role"
            in inspect.signature(client.share_dashboard).parameters
        ):
            client.share_dashboard(
                self._conn._session,
                self.id,
                groups,
                objects,
                perms,
                grant_role if grant_role is not None else False,
            )
        else:
            client.share_dashboard(
                self._conn._session, self.id, groups, objects, perms
            )
        return {"shared": self.id, "groups": groups}

    def unshare(self, groups, objects, permissions):
        """Revoke a previously granted share.

        Parameters
        ----------
        groups : list of str
        objects : list of str
        permissions : dict
            Same spelling rules as ``share()``.

        Returns
        -------
        result : dict
            ``{"unshared": id, "groups": groups}``
        """
        perms = _dashboard_permissions(permissions)
        self._conn._client.unshare_dashboard(
            self._conn._session, self.id, groups, objects, perms
        )
        return {"unshared": self.id, "groups": groups}

    def grantees(self):
        """List the grantees of this dashboard.

        Returns
        -------
        grantees : list of dict
            One dict per grantee, keyed by the thrift spec field names
            of ``TDashboardGrantees``.
        """
        grantees = self._conn._client.get_dashboard_grantees(
            self._conn._session, self.id
        )
        out = []
        for g in grantees:
            tspec = getattr(g, "thrift_spec", None)
            if tspec:
                out.append({f[2]: getattr(g, f[2], None) for f in tspec if f})
            elif isinstance(g, dict):
                out.append(dict(g))
            else:
                out.append(g)
        return out

    def export(self):
        """Portable doc for gitops: name + wire state + metadata.
        Feed back via ``Dashboards.import_doc``.

        Returns
        -------
        doc : dict
            ``{"api": "immerse/1", "name", "state", "metadata",
            "exported_from"}`` — state/metadata as raw wire strings.
        """
        return {
            "api": "immerse/1",
            "name": self.name,
            "state": self.state_wire,
            "metadata": self.metadata_wire,
            "exported_from": self.id,
        }

    def validate(self, get_tables=None, get_table_details=None):
        """Validate this dashboard's stored state and metadata.

        Parameters
        ----------
        get_tables, get_table_details : callable, optional
            Catalog probes; default to the bound connection's methods.

        Returns
        -------
        result : dict
            ``{"valid", "errors", "warnings", "inventory"}``
        """
        return validate_state_doc(
            self.state_wire,
            metadata=self.metadata_wire,
            get_tables=get_tables or getattr(self._conn, "get_tables", None),
            get_table_details=get_table_details
            or getattr(self._conn, "get_table_details", None),
        )

    def create_link(self, view_metadata=""):
        """Create an Immerse link embedding this dashboard's view state.

        Parameters
        ----------
        view_metadata : str, default ""

        Returns
        -------
        token : str
        """
        return self._conn._client.create_link(
            self._conn._session, self.state_wire, view_metadata
        )


class Dashboards:
    """Bound dashboard manager — access via ``conn.dashboards``.

    Parameters
    ----------
    conn : heavyai.Connection

    Examples
    --------
    >>> for d in con.dashboards.list():
    ...     print(d.id, d.name)
    >>> dash = con.dashboards.create('new dash')
    """

    def __init__(self, conn):
        self._conn = conn

    def __iter__(self):
        return iter(self.list())

    def list(self):
        """List all dashboards as ``Dashboard`` handles.

        Returns
        -------
        dashboards : list of Dashboard
        """
        return [Dashboard(self._conn, d) for d in self._conn.get_dashboards()]

    def get(self, dashboard_id):
        """Fetch one dashboard.

        Parameters
        ----------
        dashboard_id : int

        Returns
        -------
        dash : Dashboard

        Raises
        ------
        heavydb thrift error
            Passed through unchanged when the id does not exist.
        """
        return Dashboard(self._conn, self._conn.get_dashboard(dashboard_id))

    def quick(
        self,
        name,
        charts,
        layout=None,
        title=None,
        metadata=None,
        fix=False,
    ):
        """Build a dashboard from chart dicts — the programmatic
        counterpart to ``from_template``: no template needed.

        Parameters
        ----------
        name : str
        charts : list of dict
            ``charts[id]`` entries — build them with the
            ``heavyai.immerse.chart`` builders (``rastermap``,
            ``histogram``, ``row``, ``table``, ``number``, ``text``).
            Any dict with a ``type`` key is accepted as-is.
        layout : list of dict, optional
            ``dashboard.layout`` items — build with the
            ``heavyai.immerse.layout`` presets (``grid``,
            ``map_plus_sidebar``, ``kpi_row``, ``header_row``). Item
            count must equal ``len(charts)``; each item's ``i`` is
            bound to the chart id in order. Defaults to
            ``layout.grid(n)``.
        title : str, optional
            Dashboard title inside Immerse (defaults to ``name``).
        metadata : dict or str, optional
        fix : bool, default False
            Repair omission-type state fields before validating.

        Returns
        -------
        dash : Dashboard

        Examples
        --------
        >>> from heavyai.immerse import chart, layout
        >>> dash = con.dashboards.quick('monitor', charts=[
        ...     chart.rastermap(con, 'sensors', x='lon', y='lat',
        ...                     color='temp'),
        ...     chart.histogram(con, 'sensors', 'temp', bins=30),
        ...     chart.row(con, 'sensors', 'region'),
        ... ], layout=layout.map_plus_sidebar(3))
        """
        from . import layout as _layout

        charts = list(charts)
        if not charts:
            raise ValueError("quick() needs at least one chart")
        ids = [str(i) for i in range(1, len(charts) + 1)]
        lay = list(layout) if layout is not None else _layout.grid(len(charts))
        if len(lay) != len(charts):
            raise ValueError(
                "layout has %d items for %d charts" % (len(lay), len(charts))
            )
        items = []
        for it, cid in zip(lay, ids):
            it = dict(it)
            it["i"] = cid
            items.append(it)

        # dataSources = every table any chart references, with the
        # column metadata embedded in the chart dicts (a stale key
        # here crashes every chart at load — emit only real refs)
        colmeta = {}
        order = []

        def _harvest(v, seen=None):
            if isinstance(v, dict):
                if (
                    isinstance(v.get("table"), str)
                    and isinstance(v.get("value"), str)
                    and "type" in v
                    and "label" in v
                ):
                    key = (v["table"], v["value"])
                    if key not in colmeta:
                        colmeta[key] = {
                            "table": v["table"],
                            "type": v.get("type") or "STR",
                            "precision": v.get("precision") or 0,
                            "is_array": bool(v.get("is_array")),
                            "is_dict": bool(v.get("is_dict")),
                            "is_join": bool(v.get("is_join")),
                            "name_is_ambiguous": bool(
                                v.get("name_is_ambiguous")
                            ),
                            "label": v.get("label") or v["value"],
                            "value": v["value"],
                        }
                        order.append(key)
                for x in v.values():
                    _harvest(x)
            elif isinstance(v, list):
                for x in v:
                    _harvest(x)

        sources = set()
        for ch in charts:
            _harvest(ch)
            if isinstance(ch.get("dataSource"), str):
                sources.add(ch["dataSource"])
            for sel in ch.get("dataSelections") or []:
                if isinstance(sel, dict) and isinstance(
                    (sel.get("table") or {}).get("name"), str
                ):
                    sources.add(sel["table"]["name"])
            for lyr in ch.get("layers") or []:
                if isinstance(lyr, dict) and isinstance(
                    lyr.get("dataSource"), str
                ):
                    sources.add(lyr["dataSource"])

        data_sources = {}
        for t in sorted(sources):
            data_sources[t] = {
                "alias": t,
                "columnMetadata": [colmeta[k] for k in order if k[0] == t],
            }
        primary = charts[0].get("dataSource")
        if not isinstance(primary, str):
            primary = next(iter(data_sources), None)

        tab = {
            "tabId": "t0",
            "index": 0,
            "defaultTabIndex": 0,
            "annotations": {},
            "chartAddons": {},
            "charts": dict(zip(ids, charts)),
            "cohorts": {},
            "crossLinks": [],
            "dashboard": {
                "chartContainers": [{"id": cid} for cid in ids],
                "configPanelWidth": 280,
                "copyState": {"request": False, "error": False},
                "currentDataSource": primary,
                "dataSources": data_sources,
                "filtersId": [],
                "initialization": {
                    "done": False,
                    "pending": False,
                    "error": False,
                    "counter": 0,
                },
                "layout": items,
                "loadState": {
                    "request": False,
                    "complete": False,
                    "error": False,
                },
                "parameterContainers": [],
                "privileges": {
                    "deleteDashboard": True,
                    "viewDashboard": True,
                    "editDashboard": True,
                },
                "saveState": {
                    "request": False,
                    "error": False,
                    "isSaved": False,
                    "warnUnsaved": False,
                },
                "streaming": {
                    "interval": 0,
                    "request": False,
                    "last_request": 0,
                },
                "table": primary,
                "title": title or name,
                "titleFormatted": "",
                "userConfigurableUI": {},
            },
            "filters": [],
            "filterZones": {},
            "joinDataSources": [],
            "omnifilters": [],
            "parameters": {},
            "sharedSettings": {"mappings": []},
        }
        doc = {
            "tabs": {"t0": tab},
            "sharedSettings": {"mappings": []},
            "chartAddons": {},
        }
        return self.create(name, state=doc, metadata=metadata, fix=fix)

    def create(
        self, name, state=None, metadata=None, image_hash="", fix=False
    ):
        """Create a new dashboard.

        Parameters
        ----------
        name : str
        state : dict or str, optional
            State document or wire string; enforced against the Immerse
            state contract when non-empty.
        metadata : dict or str, optional
        image_hash : str, default ""
        fix : bool, default False
            Repair omission-type state fields before validating.

        Returns
        -------
        dash : Dashboard
        """
        state = _to_wire_state(state)
        metadata = _to_wire_metadata(metadata)
        if state:
            state, _repairs = enforce_state_contract(state, fix)
        new_id = self._conn._client.create_dashboard(
            session=self._conn._session,
            dashboard_name=name,
            dashboard_state=state or "",
            image_hash=image_hash,
            dashboard_metadata=metadata or "",
        )
        return Dashboard(self._conn, self._conn.get_dashboard(new_id))

    def import_doc(self, doc, dashboard_id=None, fix=False):
        """Import a doc produced by ``Dashboard.export()``.

        Parameters
        ----------
        doc : dict
            Exported doc — accepts ``api`` values ``"immerse/1"`` and
            ``"firescore/1"`` (or none). ``state``/``metadata`` may be
            wire strings or decoded dicts.
        dashboard_id : int, optional
            When given, replace that dashboard in place (owner and
            image_hash are preserved) instead of creating a new one.
        fix : bool, default False
            Repair omission-type state fields before validating.

        Returns
        -------
        dash : Dashboard
        """
        api = doc.get("api")
        if api is not None and api not in ("immerse/1", "firescore/1"):
            raise ValueError(
                "unrecognized dashboard doc api {!r} — expected "
                "'immerse/1' or 'firescore/1'".format(api)
            )
        state = _to_wire_state(doc.get("state"))
        metadata = _to_wire_metadata(doc.get("metadata"))
        if state:
            state, _repairs = enforce_state_contract(state, fix)
        if dashboard_id:
            cur = self._conn.get_dashboard(dashboard_id)
            self._conn._client.replace_dashboard(
                self._conn._session,
                dashboard_id,
                doc.get("name") or cur.dashboard_name,
                cur.dashboard_owner,
                state or cur.dashboard_state,
                cur.image_hash or "",
                metadata or cur.dashboard_metadata,
            )
            return Dashboard(
                self._conn, self._conn.get_dashboard(dashboard_id)
            )
        new_id = self._conn._client.create_dashboard(
            session=self._conn._session,
            dashboard_name=doc.get("name") or "imported",
            dashboard_state=state,
            image_hash="",
            dashboard_metadata=metadata,
        )
        return Dashboard(self._conn, self._conn.get_dashboard(new_id))

    def from_template(self, template_id, name, params, fix=False):
        """Instantiate a dashboard from a template: fetch the template
        doc, substitute ``{{PARAM}}`` tokens in state+metadata, enforce
        the state contract and create a new dashboard.

        Param values are inserted as JSON literals — strings get quoted,
        numbers/bools/objects serialize, and a string that already
        parses as JSON is inserted verbatim (so callers can pass
        structured values like ``{"sql": "SELECT ..."}``).

        Note: the template's state is decoded to JSON text before
        substitution and re-encoded after — ``{{PARAM}}`` tokens work
        in base64 wire form and raw JSON alike.

        Parameters
        ----------
        template_id : int
        name : str
            Name for the new dashboard.
        params : dict
            ``{PARAM: value}`` substitutions.
        fix : bool, default False
            Repair omission-type state fields before validating.

        Returns
        -------
        dash : Dashboard
        info : dict
            ``{"warnings": [...], "repaired": [...]}`` — warnings flag
            any ``{{PARAM}}`` tokens left unsubstituted.
        """
        tpl = self._conn.get_dashboard(template_id)

        def _sub(raw):
            out = raw or ""
            for k, v in (params or {}).items():
                # JSON literal for the value: strings get quoted,
                # numbers/bools/objects serialize; a string that
                # already parses as JSON is inserted verbatim (lets
                # callers pass structured values like
                # {"sql": "SELECT ..."}).
                lit = (
                    json.dumps(v)
                    if not isinstance(v, str)
                    else (v if _looks_like_json(v) else json.dumps(v))
                )
                # '"{{k}}"' first (string-slot usage), then bare {{k}}.
                # ({{ }} are literal in %-formatting, so concatenate.)
                out = out.replace('"' + "{{" + k + "}}" + '"', lit)
                out = out.replace("{{" + k + "}}", lit)
            return out

        # decode the wire state to JSON text first so {{PARAM}} tokens
        # work in base64 form too, then re-encode for storage
        tpl_doc, tpl_err = decode_wire_state(tpl.dashboard_state or "")
        tpl_state = (
            json.dumps(tpl_doc)
            if tpl_err is None and isinstance(tpl_doc, dict)
            else (tpl.dashboard_state or "")
        )
        state = _sub(tpl_state)
        metadata = _sub(tpl.dashboard_metadata or "")
        leftover = set(re.findall(r"\{\{[A-Za-z0-9_]+\}\}", state + metadata))
        warnings = (
            ["unsubstituted params remain: %s" % sorted(leftover)]
            if leftover
            else []
        )
        if state and tpl_err is None and isinstance(tpl_doc, dict):
            state = encode_wire_state(json.loads(state))
        repairs = []
        if state:
            state, repairs = enforce_state_contract(state, fix)
        new_id = self._conn._client.create_dashboard(
            session=self._conn._session,
            dashboard_name=name,
            dashboard_state=state,
            image_hash=tpl.image_hash or "",
            dashboard_metadata=metadata,
        )
        info = {"warnings": warnings, "repaired": repairs}
        return (
            Dashboard(self._conn, self._conn.get_dashboard(new_id)),
            info,
        )

    def validate(
        self,
        state,
        metadata="",
        fix=False,
        get_tables=None,
        get_table_details=None,
    ):
        """Validate a dashboard doc before storing it.

        Parameters
        ----------
        state : dict or str
        metadata : str, default ""
        fix : bool, default False
            Enforce the state contract (with repair) before validating.
        get_tables, get_table_details : callable, optional
            Catalog probes; default to the bound connection's methods.

        Returns
        -------
        result : dict
            ``{"valid", "errors", "warnings", "inventory"}``
        """
        if fix:
            state, _repairs = enforce_state_contract(
                _to_wire_state(state), True
            )
        return validate_state_doc(
            state,
            metadata=metadata,
            get_tables=get_tables or getattr(self._conn, "get_tables", None),
            get_table_details=get_table_details
            or getattr(self._conn, "get_table_details", None),
        )

    def create_link(self, view_state, view_metadata=""):
        """Create an Immerse link for an arbitrary view state.

        Parameters
        ----------
        view_state : str
            Wire (base64) view state.
        view_metadata : str, default ""

        Returns
        -------
        token : str
        """
        return self._conn._client.create_link(
            self._conn._session, view_state, view_metadata
        )

    def get_link(self, token):
        """Resolve a link token to its ``TLinkViewResult``."""
        return self._conn._client.get_link_view(self._conn._session, token)
