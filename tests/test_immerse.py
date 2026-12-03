"""Unit tests for heavyai.immerse — state-doc model, Dashboard object,
source remapping, Pool, error translation. No server required."""

import base64
import json

import pytest

from heavyai.immerse import state as st
from heavyai.immerse.dashboard import Dashboards


def _b64(doc):
    return base64.b64encode(json.dumps(doc).encode()).decode()


def _tabbed_doc():
    """Minimal tabbed state doc exercising every reference shape."""
    return {
        "tabs": {
            "tab1": {
                "dashboard": {
                    "table": "tbl_a",
                    "currentDataSource": "tbl_a",
                    "dataSources": {
                        "tbl_a": {"columnMetadata": [{"table": "tbl_a"}]}
                    },
                },
                "charts": {
                    "1": {
                        "type": "table",
                        "dataSource": "tbl_a",
                        "dimensions": [
                            {"table": "tbl_a", "column": "x"},
                            {
                                "table": "tbl_a",
                                "column": {"table": "tbl_a", "column": "y"},
                            },
                        ],
                        "measures": [{"table": "tbl_a", "column": "m"}],
                        "layers": [
                            {
                                "dataSource": "tbl_a",
                                "measures": [
                                    {"table": "tbl_a", "column": "l"}
                                ],
                            }
                        ],
                        "encoding": {
                            "x": {"field": "x"},
                            "y": {"field": "y"},
                            "color": {"field": "z", "aggregate": "AVG(w)"},
                        },
                    },
                    "2": {
                        "type": "vega-combo",
                        "dataSelections": [
                            {
                                "table": {"name": "tbl_a"},
                                "dimensions": {
                                    "xAxis": [
                                        {"table": "tbl_a", "column": "t"}
                                    ],
                                    "color": {"table": "tbl_a", "column": "c"},
                                },
                                "measures": {
                                    "size": [
                                        {"table": "tbl_a", "column": "s"}
                                    ],
                                    "color": {
                                        "table": "tbl_a",
                                        "column": "c2",
                                    },
                                },
                            },
                        ],
                    },
                },
            },
        },
        "dggs": {"tables": ["tbl_a", "tbl_b"]},
    }


class TestWireState:
    def test_decode_base64(self):
        doc, err = st.decode_wire_state(_b64({"a": 1}))
        assert err is None and doc == {"a": 1}

    def test_decode_raw_json(self):
        doc, err = st.decode_wire_state('{"b": 2}')
        assert err is None and doc == {"b": 2}

    def test_decode_empty(self):
        doc, err = st.decode_wire_state("")
        assert err is None and doc == {}

    def test_decode_garbage(self):
        doc, err = st.decode_wire_state("%%%not json%%%")
        assert doc is None and err

    def test_encode_roundtrip(self):
        doc = {"tabs": {"t": {}}}
        out, err = st.decode_wire_state(st.encode_wire_state(doc))
        assert err is None and out == doc


class TestValidate:
    def test_validate_shape(self):
        res = st.validate_state_doc(_b64(_tabbed_doc()))
        assert set(res) == {"valid", "errors", "warnings", "inventory"}
        assert isinstance(res["valid"], bool)
        assert isinstance(res["errors"], list)

    def test_validate_accepts_dict(self):
        res = st.validate_state_doc(_tabbed_doc())
        assert res["valid"] == (not res["errors"])

    def test_validate_undecodable(self):
        res = st.validate_state_doc("%%%")
        assert res["valid"] is False
        assert res["errors"]

    def test_stale_datasource_error(self):
        doc = _tabbed_doc()
        tab = doc["tabs"]["tab1"]
        tab["dashboard"]["dataSources"]["ghost_table"] = {}
        errs = st.stale_datasource_errors(
            doc, get_tables=lambda: ["tbl_a", "tbl_b"]
        )
        assert errs and any("ghost_table" in e for e in errs)

    def test_stale_datasource_joins_exempt(self):
        doc = _tabbed_doc()
        tab = doc["tabs"]["tab1"]
        tab["dashboard"]["dataSources"]["joined_view"] = {}
        doc["joinDataSources"] = [{"name": "joined_view"}]
        errs = st.stale_datasource_errors(
            doc, get_tables=lambda: ["tbl_a", "tbl_b"]
        )
        assert not errs


class TestRepairStrip:
    def test_repair_fills_missing(self):
        doc = {"tabs": {"t1": {"dashboard": {}, "charts": {}}}}
        out, changed = st.repair_state_doc(doc)
        assert out["tabs"]["t1"]["dashboard"]["privileges"]
        assert any("privileges" in c for c in changed)

    def test_repair_untabbed_noop(self):
        doc, changed = st.repair_state_doc({"charts": {}})
        assert changed == []

    def test_strip_runtime(self):
        doc = {"charts": {"1": {"hasError": True, "dcFlag": 3, "keep": 1}}}
        stripped = st.strip_runtime_doc(doc)
        assert "hasError" not in doc["charts"]["1"]
        assert doc["charts"]["1"]["keep"] == 1
        assert stripped

    def test_enforce_contract_wire_in_out(self):
        wire, repairs = st.enforce_state_contract(
            _b64({"tabs": {"t": {"dashboard": {}, "charts": {}}}}), fix=True
        )
        out, err = st.decode_wire_state(wire)
        assert err is None
        assert repairs  # privileges etc. filled

    def test_enforce_contract_rejects_bad_doc(self):
        doc = _tabbed_doc()  # combo chart misses required fields
        with pytest.raises(st.StateContractError) as ei:
            st.enforce_state_contract(_b64(doc))
        assert ei.value.errors


class TestCollectRefs:
    def test_all_shapes(self):
        refs = st.collect_refs(_tabbed_doc())
        assert "tbl_a" in refs and "tbl_b" in refs
        cols = refs["tbl_a"]
        for col in ("x", "y", "m", "l", "z", "w"):
            assert col in cols, col

    def test_referential_warnings_injected(self):
        warnings = st.referential_warnings(
            _tabbed_doc(), get_tables=lambda: ["tbl_a"], get_table_details=None
        )
        assert any("tbl_b" in w for w in warnings)


class _FakeClient:
    """Records thrift calls; serves canned responses."""

    def __init__(self):
        self.calls = []
        self.dashboards = {}
        self._next_id = 100
        self.grantees = []

    def _tdash(self, i, name, state, metadata, owner="admin"):
        from heavydb.thrift.ttypes import TDashboard

        return TDashboard(
            dashboard_id=i,
            dashboard_name=name,
            dashboard_state=state,
            dashboard_metadata=metadata,
            dashboard_owner=owner,
            image_hash="",
        )

    def get_dashboards(self, session=None):
        self.calls.append(("get_dashboards",))
        return list(self.dashboards.values())

    def get_dashboard(self, session=None, dashboard_id=None):
        self.calls.append(("get_dashboard", dashboard_id))
        return self.dashboards[dashboard_id]

    def create_dashboard(
        self,
        session=None,
        dashboard_name=None,
        dashboard_state=None,
        image_hash=None,
        dashboard_metadata=None,
    ):
        self.calls.append(("create_dashboard", dashboard_name))
        i = self._next_id
        self._next_id += 1
        self.dashboards[i] = self._tdash(
            i, dashboard_name, dashboard_state, dashboard_metadata
        )
        return i

    def replace_dashboard(
        self,
        session=None,
        dashboard_id=None,
        dashboard_name=None,
        dashboard_owner=None,
        dashboard_state=None,
        image_hash=None,
        dashboard_metadata=None,
    ):
        self.calls.append(("replace_dashboard", dashboard_id))
        self.dashboards[dashboard_id] = self._tdash(
            dashboard_id,
            dashboard_name,
            dashboard_state,
            dashboard_metadata,
            owner=dashboard_owner or "admin",
        )

    def delete_dashboard(self, session=None, dashboard_id=None):
        self.calls.append(("delete_dashboard", dashboard_id))
        self.dashboards.pop(dashboard_id, None)

    def share_dashboard(self, *a, **kw):
        self.calls.append(("share_dashboard", a, kw))

    def unshare_dashboard(self, *a, **kw):
        self.calls.append(("unshare_dashboard", a, kw))

    def get_dashboard_grantees(self, session=None, dashboard_id=None):
        self.calls.append(("get_dashboard_grantees", dashboard_id))
        return self.grantees

    def create_link(self, session=None, view_state=None, view_metadata=None):
        self.calls.append(("create_link", view_metadata))
        return "tok123"

    def get_link_view(self, session=None, link=None):
        self.calls.append(("get_link_view", link))
        return {"view_name": "v", "view_state": link}


class _FakeConn:
    def __init__(self):
        self._client = _FakeClient()
        self._session = "sess"

    def get_dashboard(self, dashboard_id):
        return self._client.get_dashboard(
            session=self._session, dashboard_id=dashboard_id
        )

    def get_dashboards(self):
        return self._client.get_dashboards(session=self._session)

    def get_dashboard_owner(self, name):
        return "admin"

    def duplicate_dashboard(
        self, dashboard_id, new_name=None, source_remap=None
    ):
        return self._client.create_dashboard(
            session=self._session,
            dashboard_name=new_name or "copy",
            dashboard_state="{}",
            image_hash="",
            dashboard_metadata="{}",
        )


@pytest.fixture()
def conn():
    c = _FakeConn()
    c._client.dashboards[7] = c._client._tdash(
        7, "dash7", _b64(_tabbed_doc()), '{"table": "tbl_a"}'
    )
    c._client.dashboards[8] = c._client._tdash(
        8, "dash8", _b64({"tabs": {}}), "{}"
    )
    return c


class TestDashboard:
    def test_list_get(self, conn):
        ds = Dashboards(conn)
        names = sorted(d.name for d in ds.list())
        assert names == ["dash7", "dash8"]
        d = ds.get(7)
        assert d.id == 7 and d.owner == "admin"

    def test_state_decoded(self, conn):
        d = Dashboards(conn).get(7)
        assert "tabs" in d.state
        assert d.metadata["table"] == "tbl_a"

    def test_set_state_and_save(self, conn):
        d = Dashboards(conn).get(7)
        d.set_state({"tabs": {"t": {"dashboard": {}, "charts": {}}}}, fix=True)
        d.save()
        assert ("replace_dashboard", 7) in conn._client.calls
        doc, err = st.decode_wire_state(
            conn._client.dashboards[7].dashboard_state
        )
        assert err is None and "t" in doc["tabs"]

    def test_replace_partial(self, conn):
        out = Dashboards(conn).get(7).replace(name="renamed")
        assert out["updated"] == 7
        assert conn._client.dashboards[7].dashboard_name == "renamed"

    def test_delete(self, conn):
        Dashboards(conn).get(8).delete()
        assert 8 not in conn._client.dashboards

    def test_share_unshare_grantees(self, conn):
        d = Dashboards(conn).get(7)
        d.share(groups=["g1"], objects=["dash"], permissions={"view": True})
        d.unshare(groups=["g1"], objects=["dash"], permissions={"view": True})
        names = [c[0] for c in conn._client.calls]
        assert "share_dashboard" in names
        assert "unshare_dashboard" in names
        assert d.grantees() == []

    def test_export_import_roundtrip(self, conn):
        ds = Dashboards(conn)
        doc = ds.get(8).export()  # dash8's {"tabs": {}} is contract-valid
        assert doc["api"] == "immerse/1"
        new = ds.import_doc(doc)
        assert new.name == "dash8"
        doc2, _ = st.decode_wire_state(new._tdashboard.dashboard_state)
        assert "tabs" in doc2

    def test_from_template(self, conn):
        c = _FakeConn()
        c._client.dashboards[1] = c._client._tdash(
            1, "tpl", _b64({"tabs": {}, "x": "{{P}}"}), "{}"
        )
        ds = Dashboards(c)
        dash, info = ds.from_template(1, "new", {"P": 42}, fix=False)
        assert dash.name == "new"
        # {{P}} substituted through the base64 wire form
        new_state, _ = st.decode_wire_state(
            c._client.dashboards[dash.id].dashboard_state
        )
        assert new_state["x"] == 42

    def test_from_template_unsubstituted_warns(self, conn):
        c = _FakeConn()
        c._client.dashboards[1] = c._client._tdash(
            1, "tpl", _b64({"tabs": {}, "x": "{{MISSING}}"}), "{}"
        )
        dash, info = Dashboards(c).from_template(1, "n", {}, fix=False)
        assert info["warnings"]

    def test_create_link(self, conn):
        d = Dashboards(conn).get(7)
        tok = d.create_link(view_metadata="{}")
        assert tok == "tok123"
        assert Dashboards(conn).get_link(tok)["view_name"] == "v"


class TestSourceRemap:
    def test_remap_all_ref_shapes(self, conn):
        from heavyai._transforms import _change_dashboard_sources

        td = conn._client._tdash(
            9, "d", _b64(_tabbed_doc()), '{"table": "tbl_a, tbl_b"}'
        )
        out = _change_dashboard_sources(td, {"tbl_a": {"name": "tbl_new"}})
        doc, _ = st.decode_wire_state(out.dashboard_state)
        tab = doc["tabs"]["tab1"]
        dash = tab["dashboard"]
        assert dash["table"] == "tbl_new"
        assert dash["currentDataSource"] == "tbl_new"
        assert "tbl_new" in dash["dataSources"]
        assert "tbl_a" not in dash["dataSources"]
        ch = tab["charts"]["1"]
        assert ch["dataSource"] == "tbl_new"
        assert ch["dimensions"][0]["table"] == "tbl_new"
        assert ch["dimensions"][1]["column"]["table"] == "tbl_new"
        assert ch["measures"][0]["table"] == "tbl_new"
        assert ch["layers"][0]["dataSource"] == "tbl_new"
        sel = tab["charts"]["2"]["dataSelections"][0]
        assert sel["table"]["name"] == "tbl_new"
        assert sel["dimensions"]["xAxis"][0]["table"] == "tbl_new"
        assert doc["dggs"]["tables"] == ["tbl_new", "tbl_b"]

    def test_plain_dict_remap(self, conn):
        from heavyai._transforms import _change_dashboard_sources

        td = conn._client._tdash(
            9, "d", _b64(_tabbed_doc()), '{"table": "tbl_a"}'
        )
        out = _change_dashboard_sources(td, {"tbl_a": "tbl_new"})
        doc, _ = st.decode_wire_state(out.dashboard_state)
        assert doc["tabs"]["tab1"]["dashboard"]["table"] == "tbl_new"


class TestPoolErrors:
    def test_pool_acquire_release(self, monkeypatch):
        from heavyai import pool as pool_mod

        made = []
        monkeypatch.setattr(
            pool_mod, "connect", lambda **kw: made.append(kw) or object()
        )
        pool = pool_mod.Pool(2, uri="heavydb://x")
        c1 = pool.acquire()
        assert c1 is not None and len(made) == 1
        pool.release(c1)
        assert pool.acquire() is c1  # idle reuse, no new connect
        assert len(made) == 1

    def test_pool_discard(self, monkeypatch):
        from heavyai import pool as pool_mod

        made = []
        monkeypatch.setattr(
            pool_mod, "connect", lambda **kw: made.append(kw) or object()
        )
        pool = pool_mod.Pool(2)
        c1 = pool.acquire()
        pool.discard(c1)
        pool.acquire()
        assert len(made) == 2

    def test_error_translate(self):
        from heavyai import _errors
        from heavydb.exceptions import OperationalError
        from thrift.transport.TTransport import TTransportException

        out = _errors.translate(TTransportException("x"))
        assert isinstance(out, OperationalError)

    def test_error_passthrough(self):
        from heavyai import _errors

        e = ValueError("keep me")
        assert _errors.translate(e) is e
