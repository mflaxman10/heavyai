# METAPLAN — heavyai Jupyter course

A self-service, numbered course teaching `heavyai` from Python in Jupyter.
Lives in `heavyai/examples/`, versioned with the SDK it teaches.

## Decisions

- **Location**: `heavyai/examples/` — `NN_name.ipynb` notebooks + `README.md`
  + this metaplan.
- **Target server**: any heavydb. Every notebook opens with the same
  connect cell reading env vars (`HEAVYDB_HOST/PORT/USER/PASSWORD/DB`,
  defaults `localhost:6274 / admin / HyperInteractive / heavyai`).
- **Data**: self-contained — notebook 02 synthesizes the course tables
  (numpy-generated sensors + a small bundled zones GeoJSON) and loads
  them. No dependency on production tables; works on a fresh instance.
- **Scope**: full stack, 11 notebooks + capstone.
- **Outputs**: notebooks ship UNEXECUTED (clean diffs); `make verify` /
  `run_all.sh` executes them top-to-bottom with `nbclient` against a
  configured server as the smoke test.

## Course data model (created in 02, reused everywhere)

- `examples_sensors` — 50k rows: `id` BIGINT, `ts` TIMESTAMP,
  `lat`/`lon` DOUBLE, `geom` POINT(4326), `temp` DOUBLE, `region` STR,
  `kind` STR. Clusters spatially (3 metros) so kmeans/DBSCAN/map demos
  look real.
- `examples_zones` — ~8 polygons: `name` STR, `geom` POLYGON(4326),
  `zone_class` STR. For spatial joins/choropleth.
- Temp tables use `_examples_tmp_*` and are always dropped.

## Curriculum

| # | Notebook | Teaches | Verifies |
|---|----------|---------|----------|
| 00 | setup_and_hello | pip/editable install, the two layers (pyheavydb thrift vs heavyai toolkit), env connect, `SELECT 1`, version probe | connection opens; `con.get_tables()` |
| 01 | querying | `con.query`→pandas, `select_ipc_arrow`, `select_ipc` (WIRE vs shm), DBAPI `execute` cursor + binds, `first_n`, when each path | df shapes/types; bind substitution |
| 02 | loading_data | `load_table(create='infer')`, `load_table_arrow` (strict dtype: int64→BIGINT only), `load_table_columnar/rowwise`, chunked loads, temp staging; builds `examples_sensors` | row counts; round-trip dtypes |
| 03 | geospatial | `create_geotable`/`load_geodataframe` (WKB path), `query_geo`→geopandas, `get_geo_catalog`, SRID/literal gotchas, ST_Within/ST_DWithin joins; builds `examples_zones` | gdf round-trip; spatial join counts |
| 04 | server_side_ml | `con.ml.frameworks`, kmeans/dbscan, `fit/predict/r2`, coefs/var_importance/trees, `models/drop_model`, `save`/`load_model` (capability-gated on build) | cluster labels sane; r² high on synthetic; model drop |
| 05 | table_functions | `con.table_function`, `cursor/sql/lit` wrappers, strict typing (INTEGER vs BIGINT, DECIMAL vs DOUBLE), reading "Supported form(s)" errors, `dry_run` | composed SQL correct; TF result df |
| 06 | runtime_udfs | `@con('double(double)')`, `register_runtime_udfs`, vectorized demo, availability guard (`--enable-runtime-udfs`) | UDF result column correct (or clean skip) |
| 07 | dashboards | `con.dashboards` list/get/export/duplicate/from_template; `immerse.chart` builders, `immerse.layout` presets, `dashboards.quick()`, link creation, cleanup delete | dashboard id returned; contract-clean; deleted |
| 08 | server_rendering | `render_vega` → PNG/PIL, minimal vega spec, when server render wins | PNG bytes >0, PIL opens |
| 09 | ops | `heavyai.Pool`, `clone_session`+`interrupt`, error taxonomy, perf playbook (first_n, arrow vs rowwise, chunking) | pool acquire/release; interrupt cancels |
| 10 | capstone | guided mini-project: explore `examples_sensors`, cluster cells with kmeans, train a temp predictor, build a 3-chart dashboard via `quick()` | end-to-end green |

## Notebook format (uniform)

1. **H1 + "In this notebook"** — 3-5 bullet objectives.
2. **Setup cell** — shared connect block (imports `examples/common.py`
   `connect()` helper so env plumbing lives in one place).
3. Concept sections: short markdown → runnable cell → expected output
   described in prose.
4. **"Try it"** exercises — cells with `# TODO:` prompts and a
   collapsed solution cell.
5. **Checkpoints** — `assert` cells validating state (row counts,
   dtypes) so a skipped/broken earlier step fails loud, not weird.
6. **Recap + next** — 3-line summary, link to next notebook.

Gotcha callouts get a `> **Gotcha:**` blockquote — populated from the
real traps we've hit (strict dtypes, BIGING/DOUBLE literal rejection,
base64/registry semantics, `DROP MODEL` identifier quoting, temp-table
cleanup, `isBinned` numOfBins crashes, deprecated chart types).

## Files

```
examples/
  METAPLAN.md          this file
  README.md            how to run, prerequisites, server matrix
  common.py            connect() from env, capability probes, cleanup helper
  data/zones.geojson   ~8 small polygons (bundled)
  00_setup_and_hello.ipynb
  ... NN_*.ipynb
  run_all.sh           nbclient execute all, reports pass/fail
```

## Capability matrix (README)

| Feature | Needs | Notebook degrades to |
|---|---|---|
| ML functions | build with ML enabled | skip with printed note |
| `ml.save/load_model` | post-persistence build | prints "not on this build" |
| Runtime UDFs | rbc + `--enable-runtime-udfs` | clean skip |
| Dashboards | Immerse on web port | state-validates only, no open-link |
| GPU paths | GPU build | notes only |

## Verification

`run_all.sh` — `jupyter nbclient`/`nbmake` executes every notebook in
order against `HEAVYDB_*`; asserts checkpoints pass; drops any
`_examples_tmp_*`/dashboard residue. First-pass target: maraathi via
tunnel (16274); a fresh docker heavydb-cpu as the "clean instance"
target (ML/UDF skips exercised there).

## Writing conventions

- Code cells ≤ ~15 lines; one idea per cell.
- Every public API used appears in the signature it actually has
  (checked against heavyai source, not memory).
- No prod-table names anywhere except commented "on your data"
  exercises.
- British-neutral prose, second person, terse.
