"""Immerse dashboard state-document model — decode, validate, repair,
strip, and reference-harvest Immerse dashboard_state/dashboard_metadata
documents. Extracted from the firescore-api service (maraathi
/data/heavyai/firescore-api/api.py); this module is the single source
of truth."""

from __future__ import annotations

import base64
import json
import re


def parse_doc(s: str, label: str, errors: list, warnings: list):
    """Structural lint of a dashboard doc field. Immerse's dashboard
    JSON is internal/undocumented — this validates parse + dict shape
    and inventories keys; it does NOT claim schema conformance."""
    if not s or not s.strip():
        warnings.append(f"{label}: empty (treated as {{}})")
        return {}
    try:
        doc = json.loads(s)
    except json.JSONDecodeError as e:
        errors.append(f"{label}: invalid JSON: {e}")
        return None
    if not isinstance(doc, dict):
        errors.append(
            f"{label}: top level is {type(doc).__name__}, " "expected object"
        )
        return None
    return doc


def inventory(
    doc: dict, prefix: str = "", depth: int = 0, cap: int = 200
) -> dict:
    """Key-path -> json-type inventory, depth-limited."""
    if depth > 4 or cap <= 0:
        return {}
    out = {}
    for k, v in doc.items():
        if len(out) >= cap:
            break
        p = f"{prefix}.{k}" if prefix else str(k)
        out[p] = type(v).__name__
        if isinstance(v, dict):
            out.update(inventory(v, p, depth + 1, cap - len(out)))
    return out


# Deep Immerse state contract — every rule maps to a verified client
# crash: wrong collection type -> "X.filter/map/length is not a
# function"; missing multi-layer fields -> Chart Render Error. Field
# types + chart internals verified against the frontend bundle and
# Catalog/SystemDashboards skeletons.
_TAB_LIST_FIELDS = ("filters", "omnifilters", "crossLinks", "joinDataSources")
_TAB_DICT_FIELDS = (
    "filterZones",
    "chartAddons",
    "cohorts",
    "annotations",
    "parameters",
    "dashboard",
    "charts",
)
_MULTI_LAYER_TYPES = {
    "geoheat",
    "pointmap",
    "linemap",
    "choropleth",
    "contour",
    "rastermap",
    "backendChoropleth",
    "windbarb",
    "deckgl",
    "deckgl-pointmap",
    "deckgl-linemap",
    "deckgl-geoheat",
    "deckgl-choropleth",
    "cross_section",
    "cross_section_terrain",
}

# rastermap (heavyai/immerse#35 — verified in the PR source, not yet
# deployed): dimension-settings.js fixes minMeasures=maxMeasures=3 with
# slots [x, y, color]; raster-utils.ts::isLayerValid requires
# layer.measures.length===3 && every(m.value && !m.isError). x/y accept
# GEO_POINT_TYPES (DOUBLE/FLOAT/DECIMAL lon-lat pair OR a POINT column —
# pointValue wraps ST_X/ST_Y); color accepts ALL_NUMERICAL_TYPES (the
# band that drives the quantitative fill scale).
_RASTERMAP_XY_TYPES = {"POINT", "FLOAT", "DOUBLE", "DECIMAL"}
_RASTERMAP_BAND_TYPES = {
    "SMALLINT",
    "TINYINT",
    "INT",
    "BIGINT",
    "FLOAT",
    "DOUBLE",
    "DECIMAL",
    "CUSTOM",
}
# Layer `type` strings the multi-layer combine switch
# (handleCombineLayers) can build inside a raster chart — anything else
# hits `default: throw "Unsuported layer type"` -> CHART_RENDER_ERROR.
# crossSection* camelCase is the PR build's spelling; cross_section*
# snake_case is what this deployed bundle persists.
_RASTER_LAYER_TYPES = {
    "geoheat",
    "pointmap",
    "windbarb",
    "linemap",
    "backendChoropleth",
    "contour",
    "rastermap",
    "crossSection",
    "crossSectionTerrain",
    "cross_section",
    "cross_section_terrain",
}
# Deprecated types in this Immerse build — absent from the Add Chart
# dialog, flagged DEPRECATED/NOT_BE_RENDERED in the bundle, routed
# through an unmaintained legacy lineChart code path. Verified live:
# `histogram` poisons the shared crossfilter of same-tab multi-layer
# charts (".length" Chart Render Error) and throws ".length" even on
# its own tab post-render. A binned-dim `table` is the supported
# distribution substitute. `bar` is vestigial: mounts with no error
# tile but renders 0 shapes AND empties every sibling dc chart
# (verified 2026-11-27, dash 203) — use `row` (dc) or vega-combo
# markType:"bar".
_DEPRECATED_CHART_TYPES = {"histogram", "line", "line2", "bar"}

# vega-combo enum domains — every value below was PUT onto dashboard
# 195 ("combo_lab") and screenshot-verified to render (2026-11-27).
_COMBO_MARK_TYPES = {"bar", "line", "area"}
_COMBO_AXES = {"primary", "secondary"}
_COMBO_LINE_STYLES = {"solid", "dashed", "dotted"}
_COMBO_DIM_TYPES = {
    "binned_numeric",
    "binned_time",
    "extract_time",
    "unbinned",
}
_COMBO_GROUPING = {"grouped", "stacked"}
_COMBO_SORTS = {"ASC", "DESC"}
_COMBO_SCALE_TYPES = {"linear", "log"}
_COMBO_ORIENTATIONS = {"column", "row"}


def combo_errors(ch, p):
    """vega-combo contract. Real config lives in dataSelections[]
    (xAxis dims, size measures w/ per-measure markSettings,
    measureTopNOptions); chart-level dimensions/measures are [{}]
    stubs. Binning lives in binSettings — the same WIDTH_BUCKET
    codegen path as legacy dims, so binned_* + null numOfBins is
    the PARTITION_COUNT TDBException again."""
    errors = []
    sels = ch.get("dataSelections")
    if not isinstance(sels, list) or not sels:
        return [
            f"{p}.dataSelections: vega-combo needs a non-empty "
            "list — this is where the real dims/measures live "
            "(chart-level dimensions/measures are [{}] stubs)"
        ]
    ids = []
    for i, s in enumerate(sels):
        sp = f"{p}.dataSelections[{i}]"
        if not isinstance(s, dict):
            errors.append(f"{sp}: not an object")
            continue
        ids.append(s.get("layerId"))
        if not isinstance((s.get("table") or {}).get("name"), str):
            errors.append(f"{sp}.table.name: missing source table")
        dims = s.get("dimensions") or {}
        ms = (s.get("measures") or {}).get("size")
        xax = dims.get("xAxis")
        if not isinstance(xax, list) or not xax:
            errors.append(
                f"{sp}.dimensions.xAxis: needs a non-empty "
                "list of dimension objects"
            )
        else:
            for j, d in enumerate(xax):
                if not isinstance(d, dict) or not d.get("column"):
                    errors.append(
                        f"{sp}.dimensions.xAxis[{j}]: dim "
                        "needs a 'column' metadata object"
                    )
        if not isinstance(ms, list) or not ms:
            errors.append(
                f"{sp}.measures.size: needs a non-empty "
                "list of measure objects"
            )
        else:
            for j, m in enumerate(ms):
                if not isinstance(m, dict):
                    errors.append(f"{sp}.measures.size[{j}]: not an " "object")
                    continue
                mk = m.get("markSettings") or {}
                if mk.get("markType") not in _COMBO_MARK_TYPES:
                    errors.append(
                        f"{sp}.measures.size[{j}].markSettings"
                        f".markType: '{mk.get('markType')}' "
                        f"not in {sorted(_COMBO_MARK_TYPES)}"
                    )
                if mk.get("axis") not in _COMBO_AXES:
                    errors.append(
                        f"{sp}.measures.size[{j}].markSettings"
                        f".axis: '{mk.get('axis')}' not in "
                        f"{sorted(_COMBO_AXES)} — dual-axis "
                        "is per-measure"
                    )
                ls = mk.get("lineStyle")
                if ls is not None and ls not in _COMBO_LINE_STYLES:
                    errors.append(
                        f"{sp}.measures.size[{j}].markSettings"
                        f".lineStyle: '{ls}' not in "
                        f"{sorted(_COMBO_LINE_STYLES)}"
                    )
                if m.get("type") == "column_aggregate" and not (
                    isinstance(m.get("column"), dict)
                    and isinstance(m.get("aggregate"), str)
                ):
                    errors.append(
                        f"{sp}.measures.size[{j}]: "
                        "column_aggregate needs 'column' "
                        "metadata + 'aggregate'"
                    )
        if dims.get("color") and isinstance(ms, list) and len(ms) > 1:
            errors.append(
                f"{sp}: dimensions.color (group-by) and "
                "multiple size measures are mutually "
                "exclusive — the group-by occupies the "
                "multi-series slot and extra measures "
                "silently drop at render"
            )
        if dims.get("color") and not isinstance(s.get("topNoptions"), dict):
            errors.append(
                f"{sp}: dimensions.color (group-by) requires "
                "topNoptions — the chart editor reads it "
                "unguarded and black-screens on mount "
                "(reading 'staticValues'); the chart renders "
                "fine without it, so this only bites when "
                "reopened in the editor"
            )
        topn = s.get("measureTopNOptions") or {}
        n = topn.get("n")
        if n is not None and (
            not isinstance(n, int) or isinstance(n, bool) or n < 1
        ):
            errors.append(f"{sp}.measureTopNOptions.n: must be an " "int > 0")
        so = topn.get("sort")
        if so is not None and so not in _COMBO_SORTS:
            errors.append(
                f"{sp}.measureTopNOptions.sort: '{so}' "
                f"not in {sorted(_COMBO_SORTS)}"
            )
    if ch.get("selectedLayerId") not in ids:
        errors.append(
            f"{p}.selectedLayerId: "
            f"'{ch.get('selectedLayerId')}' does not match "
            "any dataSelections[].layerId"
        )
    bs = ch.get("binSettings") or {}
    dt = bs.get("dimensionType")
    if dt is not None and dt not in _COMBO_DIM_TYPES:
        errors.append(
            f"{p}.binSettings.dimensionType: '{dt}' not in "
            f"{sorted(_COMBO_DIM_TYPES)}"
        )
    if dt in ("binned_numeric", "binned_time") and (
        not isinstance(bs.get("numOfBins"), int)
        or isinstance(bs.get("numOfBins"), bool)
    ):
        errors.append(
            f"{p}.binSettings.numOfBins: '{dt}' needs an "
            "int numOfBins — null serializes into "
            "WIDTH_BUCKET(..., null) -> 'PARTITION_COUNT "
            "expects an integer type' TDBException"
        )
    pr = ch.get("presentation") or {}
    o = pr.get("orientation")
    if o is not None and o not in _COMBO_ORIENTATIONS:
        errors.append(
            f"{p}.presentation.orientation: '{o}' not in "
            f"{sorted(_COMBO_ORIENTATIONS)}"
        )
    gm = (pr.get("baseDimensionAxis") or {}).get("groupingMode")
    if gm is not None and gm not in _COMBO_GROUPING:
        errors.append(
            f"{p}.presentation.baseDimensionAxis."
            f"groupingMode: '{gm}' not in "
            f"{sorted(_COMBO_GROUPING)}"
        )
    for axb in ("sizeMeasurePrimaryAxis", "sizeMeasureSecondaryAxis"):
        sct = (pr.get(axb) or {}).get("scaleType")
        if sct is not None and sct not in _COMBO_SCALE_TYPES:
            errors.append(
                f"{p}.presentation.{axb}.scaleType: "
                f"'{sct}' not in {sorted(_COMBO_SCALE_TYPES)}"
            )
    if ch.get("isNotDc") is not True:
        errors.append(
            f"{p}.isNotDc: vega-combo must set isNotDc:true "
            "(client-side vega via sql_execute, not "
            "render_vega)"
        )
    if ch.get("version") != 1:
        errors.append(f"{p}.version: vega-combo spec version must be 1")
    return errors


def rastermap_slot_errors(ms, p):
    """The [x, y, color] measure-slot contract shared by a rastermap
    chart's chart-level `measures` and each rastermap-type layer's
    `layers[].measures` (heavyai/immerse#35 — dimension-settings.js
    fixes min/maxMeasures=3; getRastermapLayerState destructures
    layerSpec.measures[0..2] POSITIONALLY and the POINT dual-fill saga
    looks slots up by name, so slots must be named x/y/color IN ORDER).
    isLayerValid requires exactly 3 slots with x/y carrying a truthy
    `value` — the color slot is the optional override: empty it means
    native RGB(A) pass-through for multi-band rasters (or the default
    fill for scalar ones), set it renders that band/field through a
    scale. A missing/malformed x or y slot fails it and the layer
    silently drops from the map (empty render, no error tile)."""
    errors = []
    if not isinstance(ms, list) or len(ms) != 3:
        return [
            f"{p}: rastermap needs exactly 3 measure slots "
            "[x, y, color] — isLayerValid requires "
            "measures.length===3 with x/y slots carrying a "
            "value; anything else silently drops the layer "
            "(empty map, no error tile)"
        ]
    for i, (m, want) in enumerate(zip(ms, ("x", "y", "color"))):
        sp = f"{p}[{i}]"
        if not isinstance(m, dict):
            errors.append(f"{sp}: rastermap slot '{want}' is not an " "object")
            continue
        if m.get("name") != want:
            errors.append(
                f"{sp}.name: '{m.get('name')}' — rastermap "
                f"slot {i} must be named '{want}' "
                "(measures are positional: 0=longitude, "
                "1=latitude, 2=band color; the POINT "
                "dual-fill saga findIndexes by name)"
            )
        if want == "color" and not m.get("value"):
            # optional override — empty is legal (native RGB or the
            # default fill); only an error state is invalid
            if m.get("isError"):
                errors.append(
                    f"{sp}: rastermap 'color' slot is "
                    "in error state — the layer silently "
                    "drops from the map"
                )
            continue
        if not m.get("value") or m.get("isError"):
            errors.append(
                f"{sp}: rastermap '{want}' slot needs a "
                "column `value` — value-less placeholders "
                "fail isLayerValid and the layer silently "
                "drops from the map"
            )
            continue
        t = m.get("type")
        if want in ("x", "y"):
            if t not in _RASTERMAP_XY_TYPES:
                errors.append(
                    f"{sp}.type: '{t}' not in GEO_POINT_TYPES "
                    f"{sorted(_RASTERMAP_XY_TYPES)} — rastermap x/y "
                    "are a DOUBLE|FLOAT|DECIMAL lon/lat pair or a "
                    "POINT column (SQL wraps ST_X/ST_Y)"
                )
        elif t not in _RASTERMAP_BAND_TYPES:
            errors.append(
                f"{sp}.type: '{t}' not in ALL_NUMERICAL_TYPES — the "
                "rastermap color slot is the numeric band measure "
                "driving the fill scale"
            )
    return errors


def rastermap_errors(ch, p):
    """rastermap contract (heavyai/immerse#35). Config lives in
    chart-level `measures` + `layers[].measures` — NOT dataSelections
    (that's vega-combo). Two render paths read different halves:
    currentLayer==='master' -> handleCombineLayers consumes layers[]
    (each layer built per its own `type`); an int/absent currentLayer
    -> getRasterLayers passes chartSpec ITSELF to createRastermapLayer,
    so chart-level measures must satisfy the same slot contract."""
    errors = []
    layers = ch.get("layers") if isinstance(ch.get("layers"), list) else []
    for i, lyr in enumerate(layers):
        if not isinstance(lyr, dict):
            continue
        ltype = lyr.get("type")
        if ltype not in _RASTER_LAYER_TYPES:
            errors.append(
                f"{p}.layers[{i}].type: '{ltype}' — the multi-layer "
                "combine switch throws 'Unsuported layer type' for "
                "anything outside "
                f"{sorted(_RASTER_LAYER_TYPES)} -> CHART_RENDER_ERROR"
            )
            continue
        if ltype != "rastermap":
            continue
        lp = f"{p}.layers[{i}]"
        errors += rastermap_slot_errors(lyr.get("measures"), f"{lp}.measures")
        if not lyr.get("dataSource"):
            errors.append(
                f"{lp}.dataSource: rastermap layer needs a "
                "source table — createRastermapLayer hands "
                "it to getCrossfilter unguarded"
            )
    if ch.get("currentLayer") != "master":
        # non-master render reads chartSpec.measures directly — the
        # master-mode layers[] spec doesn't rescue missing chart slots
        errors += rastermap_slot_errors(ch.get("measures"), f"{p}.measures")
        if not ch.get("dataSource"):
            errors.append(f"{p}.dataSource: rastermap needs a source " "table")
    return errors


def chart_errors(ch, p):
    errors = []
    if not isinstance(ch, dict):
        return [f"{p}: not an object"]
    ctype = ch.get("type")
    if ctype in _DEPRECATED_CHART_TYPES:
        alt = (
            "use 'row' (dc) or vega-combo markType:'bar'"
            if ctype == "bar"
            else "use a binned-dim 'table' for distributions"
        )
        errors.append(
            f"{p}.type: '{ctype}' is deprecated in this "
            "Immerse build (DEPRECATED/NOT_BE_RENDERED in "
            "the bundle, absent from Add Chart) — its "
            "legacy code path crashes or empties same-tab "
            f"charts; {alt}"
        )
    dims = ch.get("dimensions")
    if (
        isinstance(dims, list)
        and ctype != "vega-combo"
        and ctype not in _MULTI_LAYER_TYPES
    ):
        # vega-combo keeps [{}] stubs in dimensions/measures — real
        # config lives in dataSelections[].dimensions.xAxis/measures;
        # multi-layer geo charts keep {inactive,name,isBinned,...}
        # placeholder dims — real encoding lives in layers[].encoding
        for i, d in enumerate(dims):
            if not isinstance(d, dict):
                continue
            if not d:
                continue  # {} pads unused dim slots (UI shape) — bar's
                # mapToProps reads dimensions[1].label unguarded
            if not any(d.get(k) for k in ("column", "value", "name", "table")):
                continue  # minimal flag-object padding — UI emits
                # {inactive,isRequired,isError} for unused
                # series slots (dash 82 pie dimensions[1])
            if "column" not in d and "value" not in d and "name" not in d:
                errors.append(
                    f"{p}.dimensions[{i}]: missing " "'column'/'value'/'name'"
                )
            nb = d.get("numOfBins")
            if (
                d.get("isBinned")
                and not d.get("timeBin")
                and (not isinstance(nb, int) or isinstance(nb, bool))
            ):
                errors.append(
                    f"{p}.dimensions[{i}]: isBinned needs an "
                    "int numOfBins — null serializes verbatim "
                    "into WIDTH_BUCKET(..., null) -> "
                    "'PARTITION_COUNT expects an integer "
                    "type' TDBException, and the shared "
                    "crossfilter rejection crashes every "
                    "sibling chart with '.length'"
                )
    if ctype == "vega-combo":
        errors += combo_errors(ch, p)
    if ctype == "rastermap":
        errors += rastermap_errors(ch, p)
    if ctype in ("bar", "row"):
        # bare bar/row black-screens the WHOLE dashboard mount
        # (verified via per-chart PUT bisect on dashboard 203):
        # mapToProps reads dimensions[1].label and dc render reads
        # sortColumn.order / sortColumn.col.name, all unguarded. UI
        # pads the unused dim slot with {} — the {} skip above keeps
        # that legal. `bar` itself is additionally deprecated (see
        # _DEPRECATED_CHART_TYPES); `row` is the working dc type.
        if not isinstance(dims, list) or len(dims) < 2:
            errors.append(
                f"{p}.dimensions[1]: '{ctype}' needs a "
                "second dim slot (pad unused slots with {})"
                " — mapToProps reads dimensions[1].label "
                "unguarded and black-screens the whole "
                "dashboard mount"
            )
        sc = ch.get("sortColumn")
        if not (
            isinstance(sc, dict)
            and isinstance((sc.get("col") or {}).get("name"), str)
            and isinstance(sc.get("order"), str)
        ):
            errors.append(
                f"{p}.sortColumn: '{ctype}' needs "
                "{col:{name},index,order} (col.name is a "
                "SQL alias e.g. 'val'/'key0') — dc render "
                "reads .order/.col.name unguarded; "
                "number/table/geoheat tolerate null, "
                f"{ctype} does not"
            )
    if ctype == "table":
        # the emitted table SQL aliases dims key0..N and measures
        # col0..N (verified in heavydb log 2026-11-27: "MAX(x) AS
        # col0 ... ORDER BY <sortCol>"); 'val'/'measure0'/raw column
        # names -> SET_CHART_DATA_ERROR "Column not found".
        sc = ch.get("sortColumn")
        if sc is not None:
            name = (sc.get("col") or {}).get("name")
            if not (
                isinstance(name, str) and re.match(r"^(key|col)\d+$", name)
            ):
                errors.append(
                    f"{p}.sortColumn.col.name: '{name}' won't resolve "
                    "in table SQL — dims are aliased key0..N, "
                    "measures col0..N (null sorts fine)"
                )
    if (
        ctype == "vega-combo"
        and ch.get("data") is not None
        and "focus" not in (ch.get("data") or {})
    ):
        # data.focus is the UI's baked query-result cache;
        # fullContinuousDimensionDomain reads r.focus.map()
        # unguarded — a truthy focus-less `data` black-screens the
        # whole mount. null = compute live (fresh-chart shape).
        errors.append(
            f"{p}.data: must be null or carry a "
            "'focus' array — data:{} crashes "
            "fullContinuousDimensionDomain (reads "
            "focus.map unguarded)"
        )
    for f in ("segments", "colorRamps", "markTypes", "filters"):
        if f in ch and not isinstance(ch[f], list):
            errors.append(f"{p}.{f}: must be a list")
    if ctype in _MULTI_LAYER_TYPES:
        layers = ch.get("layers")
        if not isinstance(layers, list) or not layers:
            errors.append(
                f"{p}.layers: '{ctype}' is a multi-layer "
                "type and needs a non-empty layers array"
            )
            layers = []
        cl = ch.get("currentLayer")
        if "currentLayer" in ch and not (
            isinstance(cl, int) or cl == "master"
        ):
            errors.append(
                f"{p}.currentLayer: must be an int index "
                "into layers or 'master' (the combine-layers "
                "view)"
            )  # missing is fine — UI-created
            # pointmaps omit it (dash 157)
        mz = ch.get("mapZoomCenter")
        if not (
            isinstance(mz, dict)
            and isinstance(mz.get("zoom"), (int, float))
            and isinstance(mz.get("bounds"), dict)
        ):
            errors.append(
                f"{p}.mapZoomCenter: needs "
                "{zoom:number, center, bounds} — LayerDrawer "
                "reads .zoom unguarded"
            )

        def _has_palette(o):
            v = ((o or {}).get("color") or {}).get("val")
            return isinstance(v, list) and len(v) > 0

        if not _has_palette(ch) and not any(
            _has_palette(lyr) for lyr in layers
        ):
            errors.append(
                f"{p}: color.val palette array missing on "
                "chart and all layers (vega quantize "
                "scale.range -> 'length' crash)"
            )
        for i, lyr in enumerate(layers):
            # rastermap: the UI omits rasterLayerId entirely — layer
            # identity lives in dataSelections[].layerId (nanoid) and
            # selectedLayerId points there; the layer<->selection join
            # is positional. Verified on dash 882 chart 5 (UI-built,
            # saved, renders). Other multi-layer types still need it.
            if ctype != "rastermap" and (
                not isinstance(lyr, dict)
                or not isinstance(lyr.get("rasterLayerId"), str)
            ):
                errors.append(f"{p}.layers[{i}]: missing " "rasterLayerId")
        if ctype == "backendChoropleth":
            # spec-gen derives encoding.geocol=geo.value /
            # geoTable=geo.table from the layer's "geo" measure — a
            # missing measure/table leaves geoTable undefined and the
            # map spins forever + "Error generating preflight query"
            # (verified dash 545, 2026-11-28). isGeoTypeSupportedRaster-
            # Chart accepts layer type backendChoropleth|linemap only.
            for i, lyr in enumerate(layers):
                if not isinstance(lyr, dict):
                    continue
                ltype = lyr.get("type")
                if ltype != "backendChoropleth":
                    errors.append(
                        f"{p}.layers[{i}].type: '{ltype}' — "
                        "backendChoropleth layers must carry "
                        "type:'backendChoropleth' (isGeoTypeSupported-"
                        "RasterChart rejects 'choropleth' → geoTable/"
                        "geocol never derive → eternal map spinner)"
                    )
                gm = next(
                    (
                        m
                        for m in lyr.get("measures") or []
                        if isinstance(m, dict) and m.get("name") == "geo"
                    ),
                    None,
                )
                if gm is None:
                    errors.append(
                        f"{p}.layers[{i}].measures: needs a measure "
                        "named 'geo' (POLYGON|MULTIPOLYGON) — "
                        "choropleth derives encoding.geocol/geoTable "
                        "from it; without it the preflight query "
                        "rejects and the map renders nothing"
                    )
                else:
                    if gm.get("type") not in ("POLYGON", "MULTIPOLYGON"):
                        errors.append(
                            f"{p}.layers[{i}] 'geo' measure type "
                            f"'{gm.get('type')}' not in "
                            "POLY_GEO_TYPES (POLYGON|MULTIPOLYGON)"
                        )
                    if not gm.get("table") or not gm.get("value"):
                        errors.append(
                            f"{p}.layers[{i}] 'geo' measure needs "
                            "table+value — spec-gen reads "
                            "encoding.geocol=geo.value, geoTable="
                            "geo.table; empty → 'geoTable and geoCol "
                            "are not specified' preflight reject"
                        )
        sels = ch.get("dataSelections")
        if len(layers) > 1 and (
            not isinstance(sels, list) or len(sels) < len(layers)
        ):
            # isMultiLayer indexes dataSelections[i] PER LAYER (and
            # findIndex by layerId for filters) — N layers sharing
            # one stub -> dataSelections[1] undefined ->
            # "Cannot read properties of undefined (reading '0')"
            # Chart Render Error (verified dash 203, 2026-11-27)
            errors.append(
                f"{p}.dataSelections: multi-layer charts "
                f"need one entry per layer ({len(layers)} "
                "layers vs "
                f"{len(sels) if isinstance(sels, list) else 0}"
                " selections) — the map indexes "
                "dataSelections[i] per layer -> 'reading "
                "\\'0\\'' render error"
            )
    return errors


def state_errors(doc, path="state"):
    """Deep-contract lint of a decoded Immerse dashboard_state doc
    (the dict under the base64 wire form). Only called when the doc
    has a 'tabs' key — opaque non-tab docs pass unchecked."""
    errors = []
    for tid, tab in (doc.get("tabs") or {}).items():
        t = f"{path}.tabs.{tid}"
        if not isinstance(tab, dict):
            errors.append(f"{t}: not an object")
            continue
        for f in _TAB_LIST_FIELDS:
            if f in tab and not isinstance(tab[f], list):
                errors.append(
                    f"{t}.{f}: must be a list (Immerse "
                    "calls .filter()/.map() on it)"
                )
        for f in _TAB_DICT_FIELDS:
            if f in tab and not isinstance(tab[f], dict):
                errors.append(f"{t}.{f}: must be an object")
        dboard = tab.get("dashboard")
        if isinstance(dboard, dict) and (
            dboard.get("privileges") is None
            or not isinstance(dboard["privileges"], (dict, list))
        ):
            errors.append(
                f"{t}.dashboard.privileges: missing/invalid "
                "— RightWrapper reads .editDashboard "
                "unguarded on a null privileges -> whole-page "
                "blank. Emit the UI dict {deleteDashboard,"
                "viewDashboard,editDashboard} ([] also "
                "renders — JS objects tolerate the read)"
            )
        charts = tab.get("charts")
        if isinstance(charts, dict):
            for cid, ch in charts.items():
                errors += chart_errors(ch, f"{t}.charts.{cid}")
                # chart.filters entries are NAMES resolved via
                # omnifilter.chartFilters — dict entries (bare filter
                # objects) fail chart load with "resource not found"
                # (verified: dash 545/639 default-res pin recipe)
                chfilters = isinstance(ch, dict) and ch.get("filters")
                if isinstance(chfilters, list):
                    for fi, f in enumerate(chfilters):
                        if isinstance(f, (dict, list)):
                            errors.append(
                                f"{t}.charts.{cid}.filters[{fi}]: "
                                "must be a filter NAME (string), not "
                                "an object — bare filter objects fail "
                                "chart load ('resource not found'); "
                                "names resolve through "
                                "omnifilter.chartFilters"
                            )
            # mount reads chartContainers.map(t=>charts[t.id].type)
            # unguarded — a container id with no charts entry
            # black-screens the whole dashboard (PUT-bisect trap,
            # dashboard 434 2026-11-27). Non-chart `charts` entries
            # ({color,dcFlag,loading} bookkeeping keyed by table name)
            # have no `type` — check containers against chart entries.
            cc = (tab.get("dashboard") or {}).get("chartContainers")
            if isinstance(cc, list):
                chart_ids = {
                    k
                    for k, v in charts.items()
                    if isinstance(v, dict) and "type" in v
                }
                for i, cont in enumerate(cc):
                    cid = (
                        (cont or {}).get("id")
                        if isinstance(cont, dict)
                        else None
                    )
                    if cid not in chart_ids:
                        errors.append(
                            f"{t}.dashboard.chartContainers[{i}].id: "
                            f"'{cid}' has no charts entry — mount "
                            "reads charts[id].type unguarded and "
                            "black-screens the dashboard"
                        )
                    elif not re.match(r"^\s*[+-]?\d", str(cid)):
                        # single-source-to-multi-reducer deletes every
                        # charts key where isNaN(parseInt(key)) at load
                        # — the container lookup then hits the same
                        # unguarded charts[id].type read (dashboard 670,
                        # 2026-11-28). Keys must start numeric.
                        errors.append(
                            f"{t}.dashboard.chartContainers[{i}].id: "
                            f"'{cid}' is not numeric-parseable — the "
                            "load reducer strips non-numeric charts "
                            "keys, then mount reads charts[id].type "
                            "unguarded and black-screens the dashboard"
                        )
    for f in ("chartAdons", "parameters"):
        if f in doc and not isinstance(doc[f], dict):
            errors.append(f"{path}.{f}: must be an object")
    errors += omnifilter_errors(doc, path)
    errors += dggs_errors(doc, path)
    return errors


def dggs_errors(doc, path="state"):
    """dggs flag contract (the apply_dggs_slider.sh patch mounts a
    level slider on any chart carrying charts[i].dggs). Two modes:
    res-column omnifilter mode (DGGS choropleth tables) and
    dggs.tables table-rebind mode (rastermap — mesh queries never
    get crossfilter WHEREs, so the slider swaps the bound table).

    - tables[] entries must be keys of dashboard.dataSources — the
      rebind writes the level table into every chart's table refs,
      and an undeclared ds key is the same null.filter crash class
      as a stale dataSource entry (dash 639 PPLL saga)
    - len(tables) == len(levels) — the slider dispatches a levels
      index that resolves tables[idx]; a length skew binds the
      wrong table silently
    """
    errors = []
    for tid, tab in (doc.get("tabs") or {}).items():
        if not isinstance(tab, dict):
            continue
        t = f"{path}.tabs.{tid}"
        ds_keys = set(
            ((tab.get("dashboard") or {}).get("dataSources") or {}).keys()
        )
        for cid, ch in (tab.get("charts") or {}).items():
            dg = isinstance(ch, dict) and ch.get("dggs")
            if not isinstance(dg, dict):
                continue
            p = f"{t}.charts.{cid}.dggs"
            levels, tables = dg.get("levels"), dg.get("tables")
            if levels is not None and (
                not isinstance(levels, list) or not levels
            ):
                errors.append(
                    f"{p}.levels: must be a non-empty list "
                    "— the slider bounds by levels[i]"
                )
            if tables is not None:
                if not isinstance(tables, list) or not tables:
                    errors.append(
                        f"{p}.tables: must be a non-empty "
                        "list of dataSources keys"
                    )
                else:
                    missing = [x for x in tables if x not in ds_keys]
                    if missing:
                        errors.append(
                            f"{p}.tables: {missing} not in "
                            "dataSources — table-rebind writes these "
                            "into chart fields; an undeclared key is "
                            "the null.filter stale-ds crash"
                        )
                    if (
                        isinstance(levels, list)
                        and levels
                        and len(levels) != len(tables)
                    ):
                        errors.append(
                            f"{p}: len(levels)={len(levels)} != "
                            f"len(tables)={len(tables)} — the slider "
                            "index resolves tables[idx], a skew binds "
                            "the wrong table"
                        )
    return errors


def omnifilter_errors(doc, path="state"):
    """Omnifilter state contract — verified on dashboards 545/639 (the
    default-res pin recipe) and fixture 82 (a UI-saved crossfilter).
    Violations crash EVERY chart at load with "Cannot read properties
    of null (reading 'filter')" or wedge the renderer:

    - filterZones[*].filters[] are NAMES resolved against
      omnifilters[].name — an unresolvable name reads null.filter
    - an omnifilter needs name (str), filter (dict with filterType —
      the compiler dispatches l[filter.filterType]), dataSources
      (list); appliesTo must be GLOBAL|CHART|CROSSFILTER when set,
      and CHART/CROSSFILTER needs chartId -> a charts entry
    """
    errors = []
    for tid, tab in (doc.get("tabs") or {}).items():
        if not isinstance(tab, dict):
            continue
        t = f"{path}.tabs.{tid}"
        chart_ids = {
            str(k)
            for k, v in (tab.get("charts") or {}).items()
            if isinstance(v, dict) and "type" in v
        }
        names = set()
        for oi, om in enumerate(tab.get("omnifilters") or []):
            p = f"{t}.omnifilters[{oi}]"
            if not isinstance(om, dict):
                errors.append(f"{p}: not an object")
                continue
            if not isinstance(om.get("name"), str):
                errors.append(
                    f"{p}.name: must be a string — "
                    "filterZones[].filters resolve by name"
                )
            else:
                names.add(om["name"])
            if not isinstance(om.get("filter"), dict):
                errors.append(
                    f"{p}.filter: must be an object — the "
                    "compiler reads filter.filterType "
                    "unguarded (null.filter crash, dash 639)"
                )
            elif not om["filter"].get("filterType"):
                errors.append(
                    f"{p}.filter.filterType: missing — the "
                    "filter compiler dispatches on it"
                )
            at = om.get("appliesTo")
            if at is not None and at not in ("GLOBAL", "CHART", "CROSSFILTER"):
                errors.append(
                    f"{p}.appliesTo: '{at}' not in "
                    "{GLOBAL,CHART,CROSSFILTER}"
                )
            if (
                at in ("CHART", "CROSSFILTER")
                and om.get("chartId") is not None
                and str(om["chartId"]) not in chart_ids
            ):
                errors.append(
                    f"{p}.chartId: '{om['chartId']}' has no " "charts entry"
                )
            ds = om.get("dataSources")
            if ds is not None and not isinstance(ds, list):
                errors.append(f"{p}.dataSources: must be a list")
            cf = om.get("chartFilters")
            if cf is not None and not (
                isinstance(cf, list) and all(isinstance(x, str) for x in cf)
            ):
                errors.append(
                    f"{p}.chartFilters: must be a list of "
                    "name strings (charts[].filters resolve "
                    "through it)"
                )
        for zid, z in (tab.get("filterZones") or {}).items():
            if not isinstance(z, dict):
                continue
            for fi, fn in enumerate(z.get("filters") or []):
                if fn not in names:
                    errors.append(
                        f"{t}.filterZones.{zid}.filters[{fi}]: '{fn}' "
                        "resolves to no omnifilter — the lookup reads "
                        "null.filter and crashes every chart at load"
                    )
    return errors


def decode_wire_state(s):
    """Stored dashboard_state is base64(JSON); a raw '{}' JSON state
    also occurs in the wild. Returns (doc, err)."""
    s = (s or "").strip()
    if not s:
        return {}, None
    try:
        d = json.loads(s)
        if isinstance(d, dict):
            return d, None
    except Exception:
        pass
    try:
        d = json.loads(base64.b64decode(s))
        if isinstance(d, dict):
            return d, None
        return None, "decoded payload is not a JSON object"
    except Exception as e:
        return None, f"not base64+JSON or raw JSON: {e}"


def repair_state_doc(doc):
    """Fill fields Immerse reads unguarded, each backed by a verified
    crash class — reject-for-crashes, repair-for-omissions. Only
    missing/null keys are written; set values are never touched.
    Returns (doc, [changed paths]).

    rastermap deliberately gets NO repairs: its required fields are
    source-column references (x/y/color slots, dataSource) with no
    guessable default — a fabricated column name would render an
    empty map, which is worse than a rejection."""
    changed = []
    if not isinstance(doc, dict) or "tabs" not in doc:
        return doc, changed
    for tid, tab in (doc.get("tabs") or {}).items():
        if not isinstance(tab, dict):
            continue
        dboard = tab.get("dashboard")
        if isinstance(dboard, dict):
            if dboard.get("privileges") is None:
                dboard["privileges"] = {
                    "deleteDashboard": True,
                    "viewDashboard": True,
                    "editDashboard": True,
                }
                changed.append(f"tabs.{tid}.dashboard.privileges")
            if dboard.get("streaming") is None:
                dboard["streaming"] = {
                    "interval": 0,
                    "request": False,
                    "last_request": 0,
                }
                changed.append(f"tabs.{tid}.dashboard.streaming")
            if dboard.get("configPanelWidth") is None:
                dboard["configPanelWidth"] = 280
                changed.append(f"tabs.{tid}.dashboard." "configPanelWidth")
        if tab.get("sharedSettings") is None:
            tab["sharedSettings"] = {"mappings": []}
            changed.append(f"tabs.{tid}.sharedSettings")
        for f in _TAB_LIST_FIELDS:
            if tab.get(f) is None:
                tab[f] = []
                changed.append(f"tabs.{tid}.{f}")
        for f in _TAB_DICT_FIELDS:
            if tab.get(f) is None:
                tab[f] = {}
                changed.append(f"tabs.{tid}.{f}")
        for cid, chart in (tab.get("charts") or {}).items():
            if (
                not isinstance(chart, dict)
                or chart.get("type") != "vega-combo"
            ):
                continue
            for i, sel in enumerate(chart.get("dataSelections") or []):
                if not isinstance(sel, dict):
                    continue
                has_color = bool((sel.get("dimensions") or {}).get("color"))
                if has_color and not isinstance(sel.get("topNoptions"), dict):
                    sel["topNoptions"] = {
                        "allOthers": {
                            "key": "others0",
                            "color": "#888888",
                            "disabled": False,
                            "isAllOther": True,
                        },
                        "n": 5,
                        "measure": {
                            "type": "count",
                            "table": (sel.get("table") or {}).get("name"),
                        },
                        "sort": "DESC",
                        "showAllOthersInLegend": False,
                        "allowNullKeys": True,
                        "defaultDeterministicColoring": True,
                        "palette": {
                            "key": "Set2",
                            "name": "Set2",
                            "type": "ordinal",
                        },
                    }
                    changed.append(
                        f"tabs.{tid}.charts.{cid}"
                        f".dataSelections[{i}].topNoptions"
                    )
    if doc.get("sharedSettings") is None:
        doc["sharedSettings"] = {"mappings": []}
        changed.append("sharedSettings")
    if doc.get("chartAddons") is None:
        doc["chartAddons"] = {}
        changed.append("chartAddons")
    return doc, changed


# Runtime-only bookkeeping Immerse writes into the redux chart slice.
# mapStateToProps already dissocs these from chartSpec, so a persisted
# copy is never meaningful — and a saved charts[N].hasError/dataError
# is POISON: the next open re-reads it at mount validation, the chart
# card unmounts inside componentDidMount's dispatch chain, the mount
# saga (Ve) exits on the dead chart div, and the dead state is saved
# again on the next write (dashboard 1336, 2026-11-28). Stripped
# unconditionally at the write boundary. Measure/dimension isError is
# deliberately NOT stripped — it flags real spec damage and stays a
# contract error (an isError'd color slot still -> 400).
_CHART_RUNTIME_FIELDS = (
    "hasError",
    "dataError",
    "dcFlag",
    "loading",
    "error",
    "errorType",
)


def strip_runtime_fields(ch, path, stripped):
    """Remove _CHART_RUNTIME_FIELDS from one charts entry and each of
    its layers[] entries; appends stripped paths."""
    if not isinstance(ch, dict):
        return
    for f in _CHART_RUNTIME_FIELDS:
        if f in ch:
            del ch[f]
            stripped.append(f"{path}.{f}")
    for i, lyr in enumerate(ch.get("layers") or []):
        strip_runtime_fields(lyr, f"{path}.layers[{i}]", stripped)


def strip_runtime_doc(doc):
    """Strip runtime-only chart fields across a dashboard_state doc —
    tabs.<tid>.charts plus a defensive top-level charts dict (runtime
    state.charts shape). Returns [stripped paths]."""
    stripped = []
    if not isinstance(doc, dict):
        return stripped
    if isinstance(doc.get("charts"), dict):
        for cid, ch in doc["charts"].items():
            strip_runtime_fields(ch, f"state.charts.{cid}", stripped)
    for tid, tab in (doc.get("tabs") or {}).items():
        if not isinstance(tab, dict):
            continue
        for cid, ch in (tab.get("charts") or {}).items():
            strip_runtime_fields(
                ch, f"state.tabs.{tid}.charts.{cid}", stripped
            )
    return stripped


class StateContractError(ValueError):
    """Raised by enforce_state_contract when a state doc fails wire
    decode or violates the Immerse state contract. For contract
    violations the error list rides on `.errors` (the service raised
    HTTPException(400) with the same payload in `detail`)."""

    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or []


def enforce_state_contract(state, fix=False, get_tables=None):
    """Reject a dashboard_state that would crash Immerse, before it is
    stored — heavydb persists the string verbatim and a bad doc then
    bricks every client that opens the dashboard. With fix=True,
    omission-type fields are repaired first (see repair_state_doc).
    Runtime-only chart fields (hasError/dataError/dcFlag/loading/
    error/errorType) are stripped unconditionally — persisting them
    self-perpetuates a dead chart card. Returns (possibly-repaired
    state string, [repaired/stripped paths]).

    get_tables is an optional zero-arg callable -> iterable[str] of
    live table names, forwarded to stale_datasource_errors for the
    catalog-backed dataSources check; without it that check degrades
    to no errors (same best-effort downgrade as a catalog failure).
    Decode/contract failures raise StateContractError."""
    if not state or not state.strip():
        return state, []
    doc, err = decode_wire_state(state)
    if err:
        raise StateContractError(
            f"dashboard_state: {err} — not a storable Immerse doc"
        )
    repairs = []
    if isinstance(doc, dict) and "tabs" in doc:
        if fix:
            doc, repairs = repair_state_doc(doc)
        repairs += strip_runtime_doc(doc)
        errs = state_errors(doc) + stale_datasource_errors(doc, get_tables)
        if errs:
            raise StateContractError(
                "dashboard_state violates the Immerse state contract",
                errors=errs,
            )
    if repairs or state.strip().startswith("{"):
        # Immerse decodes dashboard_state with atob — raw JSON stores
        # fine through thrift but bricks the dashboard on open
        # (dashboard 669). Normalize the wire form to base64; clean
        # b64 inputs pass through byte-identical.
        state = base64.b64encode(
            json.dumps(doc, separators=(",", ":")).encode()
        ).decode()
    return state, repairs


def collect_refs(doc):
    """Harvest (table, column) refs a dashboard state mentions —
    chart.dataSource, dims (both {column:name} legacy and
    {column:{...colmeta}} UI shapes), combo dataSelections, raster
    layers[] (geoheat/choro nest their own dims+measures+encoding),
    encoding x/y/color fields, and AGG(col) aggregate strings.
    Measures carry their column in `value` (not `column`); plain
    identifiers only — '*' and custom SQL expressions are skipped."""
    import re as _re

    refs = {}  # tname -> set(colnames)

    def _ref(tname, col=None):
        if isinstance(tname, str) and tname:
            refs.setdefault(tname, set())
            if isinstance(col, str) and col:
                refs[tname].add(col)

    def _plain_ident(v):
        return (
            isinstance(v, str)
            and _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v or "") is not None
        )

    def _dim_ref(d):
        if not isinstance(d, dict):
            return
        if d.get("custom"):
            _ref(d.get("table"))
            return
        c = d.get("column")
        if isinstance(c, dict):
            _ref(c.get("table") or d.get("table"), c.get("column"))
        elif isinstance(c, str):
            _ref(d.get("table"), c)
        else:
            _ref(d.get("table"))
        v = d.get("value")
        if _plain_ident(v) and v != "*":
            _ref(d.get("table"), v)

    def _encoding_ref(enc, table):
        if not isinstance(enc, dict):
            return
        for axis in ("x", "y"):
            a = enc.get(axis)
            if isinstance(a, dict) and _plain_ident(a.get("field")):
                _ref(table, a["field"])
        col = enc.get("color")
        if isinstance(col, dict):
            if _plain_ident(col.get("field")):
                _ref(table, col["field"])
            agg = col.get("aggregate")
            if isinstance(agg, str):
                for inner in _re.findall(
                    r"(?:AVG|SUM|MIN|MAX|COUNT|STDDEV\w*)\(([^)]+)\)",
                    agg,
                    _re.I,
                ):
                    inner = inner.strip()
                    if _plain_ident(inner) and inner != "*":
                        _ref(table, inner)

    def _chart_refs(ch):
        if not isinstance(ch, dict):
            return
        _ref(ch.get("dataSource"))
        _ref(ch.get("table"))
        table = ch.get("dataSource") or ch.get("table")
        for d in ch.get("dimensions") or []:
            _dim_ref(d)
        for m in ch.get("measures") or []:
            _dim_ref(m)
        _encoding_ref(ch.get("encoding"), table)
        for layer in ch.get("layers") or []:
            if not isinstance(layer, dict):
                continue
            lt = layer.get("dataSource") or table
            _ref(lt)
            for d in layer.get("dimensions") or []:
                _dim_ref(d)
            for m in layer.get("measures") or []:
                if isinstance(m, dict) and not m.get("table"):
                    m = dict(m, table=lt)
                _dim_ref(m)
            _encoding_ref(layer.get("encoding"), lt)
        for s in ch.get("dataSelections") or []:
            if not isinstance(s, dict):
                continue
            _ref((s.get("table") or {}).get("name"))
            sd = s.get("dimensions") or {}
            for d in sd.get("xAxis") or []:
                _dim_ref(d)
            _dim_ref(sd.get("color"))
            sm = s.get("measures") or {}
            for m in sm.get("size") or []:
                if isinstance(m, dict):
                    _ref(m.get("table"))
                    _dim_ref(m)
            _dim_ref(sm.get("color"))

    for tab in (doc.get("tabs") or {}).values():
        if not isinstance(tab, dict):
            continue
        # dashboard.dataSources keys are table names — a stale key
        # crashes every chart at load ("reading 'filter'", dash 639)
        for tname in (tab.get("dashboard") or {}).get("dataSources") or {}:
            _ref(tname)
        for ch in (tab.get("charts") or {}).values():
            _chart_refs(ch)
    # dggs.tables are pyramid table refs as bare strings in a LIST —
    # the dashboard_cruft trap: a missing one breaks the level slider
    for t in (doc.get("dggs") or {}).get("tables") or []:
        _ref(t)
    return refs


def referential_warnings(doc, get_tables=None, get_table_details=None):
    """Check every table/column a dashboard references against the live
    catalog — warnings only (a dashboard may legitimately point at a
    table that is imported later). Best-effort: catalog failures
    downgrade to an empty list rather than breaking the lint.

    Catalog access is injected: get_tables() -> iterable[str],
    get_table_details(tname) -> object with .row_desc of objects with
    .col_name. Without get_tables returns []; without get_table_details
    only unknown-table warnings are emitted (column checks skipped)."""
    refs = collect_refs(doc)
    if not refs or not get_tables:
        return []
    warnings = []
    try:
        names = set(get_tables())
        for tname in sorted(refs):
            if tname not in names:
                warnings.append(f"references unknown table " f"'{tname}'")
                continue
            cols = refs[tname]
            if not cols or not get_table_details:
                continue
            try:
                det = get_table_details(tname)
                have = {c.col_name for c in det.row_desc}
            except Exception:
                continue
            for c in sorted(cols - have):
                warnings.append(
                    f"references unknown column " f"'{c}' on table '{tname}'"
                )
    except Exception:
        return []
    return warnings


def stale_datasource_errors(doc, get_tables=None):
    """dashboard.dataSources keys name the tables a dashboard queries —
    a key for a table that doesn't exist crashes EVERY chart at load
    ("Cannot read properties of null (reading 'filter')", dashboard
    639 — masked by a broken setChartDataError reporter). Catalog-
    backed hard error: unlike chart.dataSource refs (which fail one
    chart), this kills the whole dashboard. Best-effort: catalog
    failure downgrades to no errors rather than blocking writes.

    Catalog access is injected: get_tables() -> iterable[str] of live
    table names. Without it (or on any catalog error), returns []."""
    keys = set()
    for tab in (doc.get("tabs") or {}).values():
        if not isinstance(tab, dict):
            continue
        for tname in (tab.get("dashboard") or {}).get("dataSources") or {}:
            keys.add(tname)
    if not keys:
        return []
    # joinDataSources are legal dataSource keys without a backing table
    # (getTablesForDataSource resolves them to their member tables) —
    # collect their names/ids at doc and tab level so they pass
    joins = set()
    sources = list(doc.get("joinDataSources") or [])
    for tab in (doc.get("tabs") or {}).values():
        if isinstance(tab, dict):
            sources += list(tab.get("joinDataSources") or [])
    for j in sources:
        if isinstance(j, dict):
            joins.update(v for v in (j.get("name"), j.get("id")) if v)
        elif isinstance(j, str):
            joins.add(j)
    keys -= joins
    if not keys:
        return []
    if get_tables is None:
        return []
    try:
        names = set(get_tables())
    except Exception:
        return []
    return [
        f"dashboard.dataSources key '{t}' is not a live table — "
        "a stale key crashes every chart at load "
        "(remove it or point it at an existing table)"
        for t in sorted(keys - names)
    ]


def semantic_warnings(doc, get_tables=None, get_table_details=None):
    """Immerse-runtime semantics beyond schema cross-refs.

    - chart.filters entries are NAMES resolved through the tab's
      omnifilters — a dangling name is editing-session residue. At
      runtime it degrades into a literal equality filter on the
      chart's dimension (filters:["9"] cloned from a template
      rendered as IncName = '9' — zero rows, null color-scale stats,
      invisible choropleth, NULL legend chip; dash 1554, 2026-12-02).
    - a dggs key activates the resolution-slider/structural-reset
      machinery; res-column mode requires the chart's table to
      actually carry resCol — cloned onto a plain table the resets
      fire against nothing and renders destabilize.

    The dggs res-column check is catalog-backed; catalog access is
    injected as in referential_warnings (get_tables() ->
    iterable[str], get_table_details(tname) -> object with .row_desc
    of objects with .col_name). Without both, that check is skipped;
    the dangling-filter warnings are doc-only and always run."""
    warnings = []
    dangling = []
    dggs_checks = []  # (path, table, rescol)
    for tid, tab in (doc.get("tabs") or {}).items():
        if not isinstance(tab, dict):
            continue
        t = f"state.tabs.{tid}"
        omni_names = set()
        for om in tab.get("omnifilters") or []:
            if isinstance(om, dict) and om.get("name") is not None:
                omni_names.add(str(om["name"]))
        for cid, ch in (tab.get("charts") or {}).items():
            if not isinstance(ch, dict):
                continue
            for fi, f in enumerate(ch.get("filters") or []):
                if isinstance(f, str) and f not in omni_names:
                    dangling.append(
                        f"{t}.charts.{cid}.filters[{fi}]: '{f}' "
                        "resolves to no omnifilter — session residue "
                        "that degrades into a literal dimension "
                        "filter at runtime (the IncName='9' "
                        "invisible-choropleth class); strip it or "
                        "define the omnifilter it names"
                    )
            dg = ch.get("dggs")
            if isinstance(dg, dict) and not dg.get("tables"):
                rescol = dg.get("resCol") or "res"
                table = (
                    dg.get("table") or ch.get("dataSource") or ch.get("table")
                )
                if isinstance(table, str) and table:
                    dggs_checks.append(
                        (f"{t}.charts.{cid}.dggs", table, rescol)
                    )
    warnings += dangling
    if dggs_checks and get_tables and get_table_details:
        try:
            names = set(get_tables())
            for p, table, rescol in dggs_checks:
                if table not in names:
                    continue  # unknown-table warning already fires
                try:
                    det = get_table_details(table)
                    have = {c.col_name for c in det.row_desc}
                except Exception:
                    continue
                if rescol not in have:
                    warnings.append(
                        f"{p}: res-column mode on table "
                        f"'{table}' which has no '{rescol}' "
                        "column — cloned dggs machinery activates "
                        "resets/slider against a plain table; "
                        "strip the dggs key unless this really is "
                        "a DGGS table"
                    )
        except Exception:
            pass
    return warnings


def json_diff(a, b, path: str, out: dict):
    """Recursive diff: out gains added/removed/changed key paths."""
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() - b.keys():
            out["removed"][f"{path}{k}"] = a[k]
        for k in b.keys() - a.keys():
            out["added"][f"{path}{k}"] = b[k]
        for k in a.keys() & b.keys():
            json_diff(a[k], b[k], f"{path}{k}.", out)
    elif a != b:
        out["changed"][path.rstrip(".")] = {"a": a, "b": b}


def looks_like_json(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except Exception:
        return False


def encode_wire_state(doc: dict) -> str:
    """Inverse of decode_wire_state: base64(JSON) wire format."""
    return base64.b64encode(json.dumps(doc).encode()).decode()


def _input_doc(value, label, errors, warnings):
    """Normalize a state/metadata input to a decoded doc: dicts pass
    through, strings decode as base64(JSON) wire form or raw JSON
    (decode_wire_state covers both). Undecodable strings fall back to
    parse_doc so the lint reports its canonical error."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        errors.append(
            f"{label}: expected a dict or string, got "
            f"{type(value).__name__}"
        )
        return None
    if value.strip():
        doc, err = decode_wire_state(value)
        if doc is not None:
            return doc
    return parse_doc(value, label, errors, warnings)


def validate_state_doc(
    state, metadata="", get_tables=None, get_table_details=None
):
    """Full state-document validation, mirroring the Immerse API
    /dashboards/schema endpoint.

    state/metadata may be wire strings (base64(JSON) or raw JSON) or
    already-decoded dicts. Returns {"valid": bool, "errors": [...],
    "warnings": [...], "inventory": {...}}.

    get_tables/get_table_details are optional catalog accessors (see
    referential_warnings); without them the catalog-backed checks
    degrade to no errors/warnings, same as a catalog failure."""
    errors: list = []
    warnings: list = []
    st_doc = _input_doc(state, "state", errors, warnings)
    md_doc = _input_doc(metadata, "metadata", errors, warnings)
    if st_doc is not None and "tabs" in st_doc:
        errors += state_errors(st_doc)
        errors += stale_datasource_errors(st_doc, get_tables)
        warnings += referential_warnings(st_doc, get_tables, get_table_details)
        warnings += semantic_warnings(st_doc, get_tables, get_table_details)
    inv = {}
    for label, doc in (("state", st_doc), ("metadata", md_doc)):
        if doc is not None:
            inv[label] = inventory(doc)
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "inventory": inv,
    }
