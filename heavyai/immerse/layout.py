"""Immerse dashboard layout presets — produce ``dashboard.layout``
position lists for ``Dashboards.quick()``.

Immerse positions charts on a react-grid-layout grid ~30 units wide
(the ``w`` of every item in a row sums to 30). Each item:
``{w, h, x, y, i, minW, minH, moved, static}`` where ``i`` is the
chart id — ``quick()`` rewrites ``i`` to the real chart ids in order,
so presets just decide widths/heights/positions for N charts.

Example
-------
>>> con.dashboards.quick('mon', charts=[map_ch, hist, tbl],
...                      layout=layout.map_plus_sidebar(3))
"""

from __future__ import annotations

GRID_W = 30  # Immerse layout grid width in units


def _item(x, y, w, h):
    return {
        "w": w,
        "h": h,
        "x": x,
        "y": y,
        "i": "",  # bound to the chart id by Dashboards.quick()
        "minW": 4,
        "minH": 4,
        "moved": False,
        "static": False,
    }


def grid(n, cols=2, row_h=18):
    """Equal-width tiles, ``cols`` per row."""
    if n < 1 or cols < 1:
        raise ValueError("n and cols must be >= 1")
    w = GRID_W // cols
    items = []
    for i in range(n):
        r, c = divmod(i, cols)
        cw = w if c < cols - 1 else GRID_W - w * (cols - 1)
        items.append(_item(c * w, r * row_h, cw, row_h))
    return items


def stack(n, row_h=18):
    """Full-width rows."""
    return grid(n, cols=1, row_h=row_h)


def map_plus_sidebar(n, map_w=20, row_h=16, map_h=None):
    """One large left tile + right column of n-1 stacked tiles.

    The map-side 'monitor' recipe: big map + histogram/table stack.
    """
    if n < 2:
        return grid(n, cols=1, row_h=row_h)
    side_h = (map_h or row_h * max(2, n - 1)) // (n - 1)
    items = [_item(0, 0, map_w, side_h * (n - 1))]
    for i in range(1, n):
        items.append(_item(map_w, (i - 1) * side_h, GRID_W - map_w, side_h))
    return items


def kpi_row(n, h=5):
    """n small tiles across one top row — number/KPI cards."""
    w = GRID_W // n
    return [
        _item(i * w, 0, w if i < n - 1 else GRID_W - w * (n - 1), h)
        for i in range(n)
    ]


def header_row(header_h, *blocks):
    """A full-width header band above other presets — vertical offsets
    each block by ``header_h``. ``blocks`` are preset item lists whose
    items are appended in order."""
    items = [_item(0, 0, GRID_W, header_h)]
    for block in blocks:
        for it in block:
            it = dict(it)
            it["y"] += header_h
            items.append(it)
    return items
