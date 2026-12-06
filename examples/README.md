# heavyai examples — a self-service course

Numbered Jupyter notebooks teaching `heavyai` end to end: connecting,
querying, loading, geospatial, server-side ML, table functions, runtime
UDFs, dashboards, server-side rendering, and ops.

## Run them

```bash
pip install heavyai jupyter pandas geopandas matplotlib pyarrow
# or, against this checkout:
pip install -e .. jupyter pandas geopandas matplotlib pyarrow

export HEAVYDB_HOST=localhost HEAVYDB_PORT=6274 \
       HEAVYDB_USER=admin HEAVYDB_PASSWORD=HyperInteractive \
       HEAVYDB_DB=heavyai          # defaults already match this

jupyter notebook                 # open 00_setup_and_hello.ipynb
```

Every notebook's setup cell calls `common.connect()` — env vars above
retarget the whole course at any server.

## Data

Notebook 02 synthesizes `examples_sensors` (~50k spatial rows) and 03
loads `data/zones.geojson` as `examples_zones`. Nothing external is
required; both tables are safe to drop and rebuild.

## Capability matrix

| Feature | Needs | Notebook behavior when absent |
|---|---|---|
| ML table functions | oneDAL/oneAPI build | 04/05 skip with a printed note |
| `ml.save/load_model` | post-persistence build | prints "not on this build" |
| Runtime UDFs | rbc + `--enable-runtime-udfs` | 06 skips cleanly |
| Dashboard open-in-browser | Immerse on the web port | 07 still creates/validates/deletes |
| GPU buffers | GPU build | 09 discusses, doesn't run |

`./run_all.sh` executes every notebook in order with `nbclient` —
the smoke test for a given server.
