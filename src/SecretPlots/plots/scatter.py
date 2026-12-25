"""Scatter plots: one marker per row, with optional groups, sizes and fit lines."""

import difflib
import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, Self

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.markers import MarkerStyle

from SecretPlots.core.colors import combined_alpha
from SecretPlots.core.data import _order, _relabel, _rename_map, numbers
from SecretPlots.core.groups import group_styles
from SecretPlots.core.missing import DropPolicy, handle_missing
from SecretPlots.core.plot import Plot
from SecretPlots.core.resolve import Style
from SecretPlots.core.stats import t_quantile as _t_quantile
from SecretPlots.errors import DataShapeError
from SecretPlots.theme import Theme

FitKind = Literal["linear", "lowess"]

_FITS = ("linear", "lowess")
#: Marker area range for size=, relative to marker_size**2.
_SIZE_RANGE = (0.4, 3.0)
_BAND_ALPHA = 0.18
_FIT_POINTS = 100
#: Shapes for style= values, after the theme's marker. All filled, so they
#: read the same at any size and keep the background outline.
_MARKERS = ("o", "s", "^", "D", "v", "P", "X", "*")


@dataclass(frozen=True)
class _Points:
    frame: pd.DataFrame  # columns x, y and optionally hue, size
    x_name: str | None
    y_name: str | None
    hue_name: str | None
    size_name: str | None
    hue_order: list[Any] | None
    style_name: str | None = None
    style_order: list[Any] | None = None


def _name(value: Hashable | None) -> str | None:
    return None if value is None else str(value)


def _points(
    data: Any,
    x: Any,
    y: Any,
    hue: Any,
    size: Any,
    hue_order: Sequence[Any] | None,
    style: Any = None,
    style_order: Sequence[Any] | None = None,
    missing: DropPolicy = "raise",
) -> _Points:
    if data is None:
        if x is None or y is None:
            raise DataShapeError(
                "Pass a DataFrame with x= and y= column names, or x= and y= as "
                "sequences of numbers"
            )
        if isinstance(x, str) or isinstance(y, str):
            raise DataShapeError(
                f"x={x!r} / y={y!r} look like column names, but no data was "
                "given; pass the DataFrame first: sp.scatter(df, x=..., y=...)"
            )
        columns = {"x": x, "y": y, "hue": hue, "size": size, "style": style}
        try:
            frame = pd.DataFrame(
                {k: pd.Series(v).array for k, v in columns.items() if v is not None}
            )
        except ValueError:
            raise DataShapeError(
                "x=, y= (and hue=/size=/style=) must have equal length"
            ) from None
        names: tuple[Any, ...] = (None, None, None, None, None)
    else:
        if isinstance(data, Mapping):
            data = pd.DataFrame(data)
        if not isinstance(data, pd.DataFrame):
            arr = np.asarray(data)
            if arr.ndim != 2 or arr.shape[1] != 2:
                raise DataShapeError(
                    "Pass a DataFrame (or dict of columns) with x= and y= names, "
                    "or an array with two columns (x, y)"
                )
            data = pd.DataFrame(arr, columns=["x", "y"])
            x, y = (x or "x"), (y or "y")
        if x is None and y is None:
            numeric = data.select_dtypes("number").columns
            if len(numeric) != 2:
                raise DataShapeError(
                    "Pass x= and y= column names. Available: "
                    + ", ".join(map(str, data.columns))
                )
            x, y = numeric
        for label, column in (
            ("x", x),
            ("y", y),
            ("hue", hue),
            ("size", size),
            ("style", style),
        ):
            if label in ("x", "y") and column is None:
                raise DataShapeError(f"Pass {label}= (a column name)")
            if column is not None and column not in data.columns:
                raise DataShapeError(
                    f"Column {column!r} not found. "
                    f"Available: {', '.join(map(str, data.columns))}"
                )
        frame = pd.DataFrame({"x": data[x].to_numpy(), "y": data[y].to_numpy()})
        for label, column in (("hue", hue), ("style", style)):
            if column is None:
                continue
            frame[label] = data[column].to_numpy()
            if isinstance(data[column].dtype, pd.CategoricalDtype):
                frame[label] = pd.Categorical(
                    frame[label], categories=data[column].cat.categories
                )
        if size is not None:
            frame["size"] = data[size].to_numpy()
        names = (x, y, hue, size, style)

    shown = {"x": names[0], "y": names[1], "size": names[3]}
    for column in ("x", "y", "size"):
        if column in frame:
            frame[column] = numbers(frame[column], shown[column] or column)
    frame = handle_missing(
        frame,
        missing,
        values=[c for c in ("x", "y", "size") if c in frame],
        keys=[c for c in ("hue", "style") if c in frame],
    )
    if hue_order is not None and "hue" not in frame:
        raise DataShapeError("hue_order= needs hue= groups")
    if style_order is not None and "style" not in frame:
        raise DataShapeError("style_order= needs a style= column")
    styles = _order(frame["style"], style_order, "style") if "style" in frame else None
    if styles is not None and len(styles) > len(_MARKERS):
        raise DataShapeError(
            f"style= has {len(styles)} values, but there are only "
            f"{len(_MARKERS)} marker shapes; use hue= for more groups"
        )
    return _Points(
        frame=frame,
        x_name=_name(names[0]),
        y_name=_name(names[1]),
        hue_name=_name(names[2]),
        size_name=_name(names[3]),
        hue_order=_order(frame["hue"], hue_order, "hue") if "hue" in frame else None,
        style_name=_name(names[4]),
        style_order=styles,
    )


# ------------------------------------------------------------------ statistics
@dataclass(frozen=True)
class _Fit:
    grid: np.ndarray
    line: np.ndarray
    band: tuple[np.ndarray, np.ndarray] | None = None
    slope: float = math.nan
    intercept: float = math.nan
    r2: float = math.nan


def _linear(x: np.ndarray, y: np.ndarray, ci: float | None, what: str) -> _Fit:
    n = len(x)
    if n < 2 or np.ptp(x) == 0:
        raise DataShapeError(
            f"A linear fit for {what} needs at least 2 different x values"
        )
    slope, intercept = np.polyfit(x, y, 1)
    grid = np.linspace(x.min(), x.max(), _FIT_POINTS)
    line = intercept + slope * grid
    resid = y - (intercept + slope * x)
    ss_res = float(np.sum(resid**2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else math.nan
    band = None
    if ci is not None:
        if n < 3:
            raise DataShapeError(
                f"A confidence band for {what} needs at least 3 points; "
                "use .fit(ci=None)"
            )
        s = math.sqrt(ss_res / (n - 2))
        sxx = float(np.sum((x - x.mean()) ** 2))
        se = s * np.sqrt(1 / n + (grid - x.mean()) ** 2 / sxx)
        t = _t_quantile(0.5 + ci / 2, n - 2)
        band = (line - t * se, line + t * se)
    return _Fit(grid, line, band, float(slope), float(intercept), r2)


def _lowess(x: np.ndarray, y: np.ndarray, frac: float, what: str) -> _Fit:
    """Local linear regression with tricube weights (no robustness passes)."""
    n = len(x)
    if n < 3 or np.ptp(x) == 0:
        raise DataShapeError(
            f"A LOWESS fit for {what} needs at least 3 points with different x"
        )
    k = min(n, max(2, math.ceil(frac * n)))
    spread = float(np.ptp(x))
    grid = np.linspace(x.min(), x.max(), _FIT_POINTS)
    line = np.empty_like(grid)
    for i, x0 in enumerate(grid):
        dist = np.abs(x - x0)
        h = np.partition(dist, k - 1)[k - 1]
        w = (
            np.clip(1 - (dist / h) ** 3, 0, None) ** 3
            if h > 0
            else (dist == 0).astype(float)
        )
        sw = w.sum()
        if sw == 0:
            # Every neighbour sits exactly at the cutoff distance h, where the
            # tricube weight is 0. Equal weights are the limit as h grows.
            w = (dist <= h).astype(float)
            sw = w.sum()
        mx, my = (w * x).sum() / sw, (w * y).sum() / sw
        sxx = (w * (x - mx) ** 2).sum()
        # Relative to the spread of x, so the fit does not depend on its units.
        flat = sxx <= 1e-12 * sw * spread**2
        slope = 0.0 if flat else (w * (x - mx) * (y - my)).sum() / sxx
        line[i] = my + slope * (x0 - mx)
    return _Fit(grid, line)


def _equation(fit: _Fit) -> str:
    sign = "-" if fit.intercept < 0 else "+"
    return (
        f"y = {fit.slope:.3g}x {sign} {abs(fit.intercept):.3g}, "
        f"R\N{SUPERSCRIPT TWO} = {fit.r2:.2f}"
    )


def _shapes(theme: Theme, values: list[Any]) -> dict[Any, str]:
    first = theme.marker or "o"
    cycle = [first, *(m for m in _MARKERS if m != first)]
    return dict(zip(values, cycle, strict=False))


def _marker_style(theme: Theme, marker: str | None = None) -> dict[str, Any]:
    marker = marker or theme.marker or "o"
    try:
        filled = MarkerStyle(marker).is_filled()
    except ValueError:
        raise ValueError(
            f"Unknown marker {marker!r}. Use a matplotlib marker such as "
            "'o', 's', '^', 'D', 'v', 'x' or '+'."
        ) from None
    if filled:
        return {
            "marker": marker,
            "linewidths": theme.marker_edge_width,
            "edgecolors": theme.axes_background,
        }
    # Line-only markers ('x', '+', ...) are all edge: a background-colored
    # outline would hide them, so they are stroked in their own color.
    return {"marker": marker, "linewidths": theme.line_width}


# ------------------------------------------------------------------------ plot
class ScatterPlot(Plot):
    """Created by [`scatter`][SecretPlots.scatter]."""

    kind = "scatter"
    _constructor = "scatter"

    def __init__(self, points: _Points) -> None:
        super().__init__()
        self._group_markers: dict[Any, str] = {}
        self._points = points
        self._fit_kind: FitKind | None = None
        self._fit_ci: float | None = 0.95
        self._fit_per_group = True
        self._fit_frac = 2 / 3
        self._fit_stats = False

    # ----------------------------------------------------------------- verbs
    def fit(
        self,
        kind: FitKind | None = "linear",
        *,
        ci: float | None = 0.95,
        per_group: bool = True,
        frac: float = 2 / 3,
        stats: bool = False,
    ) -> Self:
        """Add a fit line through the points.

        Args:
            kind: ``"linear"`` (least squares), ``"lowess"`` (local smoother)
                or ``None`` to remove the fit.
            ci: Confidence level of the shaded band around a linear fit, e.g.
                ``0.95``; ``None`` for no band. Ignored for LOWESS.
            per_group: One fit per ``hue`` group (in the group's color) instead
                of one fit through all points.
            frac: LOWESS only: fraction of the points used for each local fit,
                0 to 1. Smaller follows the data more closely.
            stats: Linear only: print the equation and R² on the plot.
        """
        if kind is not None and kind not in _FITS:
            close = difflib.get_close_matches(str(kind), _FITS, n=1)
            hint = f" Did you mean {close[0]!r}?" if close else ""
            raise ValueError(f"Unknown fit {kind!r}.{hint} Use 'linear' or 'lowess'.")
        if ci is not None and not 0 < ci < 1:
            raise ValueError("ci must be between 0 and 1, e.g. 0.95, or None")
        if not 0 < frac <= 1:
            raise ValueError("frac must be between 0 and 1")
        if stats and kind != "linear":
            raise ValueError("stats=True needs a linear fit")
        self._fit_kind = kind
        self._fit_ci = ci
        self._fit_per_group = per_group
        self._fit_frac = frac
        self._fit_stats = stats
        return self._changed()

    def grouplabels(self, labels: Sequence[Any] | Mapping[Any, Any]) -> Self:
        """Name the ``hue`` groups shown in the legend.

        Args:
            labels: New names as a list in group order or a mapping
                ``{old: new}``. The groups themselves are renamed, so later
                ``.highlight()`` or ``.colors({...})`` use the new names. When
                ``style`` is the same column as ``hue``, it is renamed too.
        """
        points = self._points
        mapping = _rename_map(points.hue_order, labels, "groups")
        frame = points.frame.copy()
        changes: dict[str, Any] = {"hue_order": list(mapping.values())}
        if "style" in frame and frame["hue"].equals(frame["style"]):
            frame["style"] = _relabel(frame["style"], mapping)
            changes["style_order"] = [mapping[v] for v in points.style_order or []]
        frame["hue"] = _relabel(frame["hue"], mapping)
        self._points = replace(points, frame=frame, **changes)
        self._renamed(mapping)
        return self._changed()

    def _renamed(self, mapping: Mapping[Any, Any]) -> None:
        super()._renamed(mapping)
        self._group_markers = {
            mapping.get(k, k): v for k, v in self._group_markers.items()
        }

    # --------------------------------------------------------------- drawing
    def _default_labels(self) -> dict[str, str | None]:
        return {"x": self._points.x_name, "y": self._points.y_name}

    def _areas(self, values: Any, base: float) -> np.ndarray:
        values = np.asarray(values, dtype=float)
        sizes = self._points.frame.get("size")
        if sizes is None:
            return np.full(values.shape, base**2)
        lo, hi = float(sizes.min()), float(sizes.max())
        rel = (values - lo) / (hi - lo) if hi > lo else np.full(values.shape, 0.5)
        small, large = _SIZE_RANGE
        return np.asarray(base**2 * (small + (large - small) * rel))

    def encode_groups(
        self, styles: Mapping[Any, Mapping[str, str]] | None = None
    ) -> Self:
        """Identify hue groups by color and marker shape, replacing style=.

        Args:
            styles: Optional hue name to color and marker mappings. A linestyle
                can be included when sharing the mapping with line plots.
        """
        groups = self._points.hue_order
        if groups is None:
            raise DataShapeError("encode_groups() needs hue= groups")
        colors, shapes, _ = group_styles(styles)
        if any(v not in shapes for v in groups[len(_MARKERS) :]):
            raise DataShapeError(
                f"Only {len(_MARKERS)} distinct marker shapes are available"
            )
        self._group_markers = shapes
        self._color_map.update(colors)
        frame = self._points.frame.copy()
        frame["style"] = frame["hue"]
        self._points = replace(
            self._points,
            frame=frame,
            style_order=list(groups),
            style_name=self._points.hue_name,
        )
        return self._data_changed()

    def _draw(self, ax: Axes, style: Style) -> None:
        theme = style.theme
        frame = self._points.frame
        groups: list[Any] = list(self._points.hue_order or [None])
        colors = self._group_colors(
            style, groups, grouped=self._points.hue_order is not None
        )
        shapes = _shapes(theme, self._points.style_order or []) | self._group_markers
        base = float(theme.marker_size or 5.0)
        areas = self._areas(frame["size"] if "size" in frame else frame["x"], base)

        for group in groups:
            in_group = (
                np.ones(len(frame), bool) if group is None else frame["hue"] == group
            )
            for value in self._points.style_order or [None]:
                mask = np.asarray(
                    in_group if value is None else in_group & (frame["style"] == value)
                )
                if not mask.any():
                    continue
                ax.scatter(
                    frame.loc[mask, "x"],
                    frame.loc[mask, "y"],
                    s=areas[mask],
                    color=colors[group],
                    alpha=combined_alpha(colors[group], theme.marker_alpha),
                    # With style= the legend gets proxy entries instead.
                    label=None if group is None or shapes else str(group),
                    zorder=2,
                    **_marker_style(theme, shapes.get(value)),
                )

        if self._fit_kind is not None:
            self._draw_fits(ax, style, groups, colors)
        self._style_axes(ax, style)
        self._legend_entries(ax, style, groups, colors, shapes)

    def _draw_fits(
        self, ax: Axes, style: Style, groups: list[Any], colors: dict[Any, str]
    ) -> None:
        theme = style.theme
        frame = self._points.frame
        per_group = self._fit_per_group and self._points.hue_order is not None
        targets: list[tuple[Any, pd.DataFrame, str]] = (
            [
                (g, rows, colors[g])
                for g in groups
                if len(rows := frame[frame["hue"] == g])  # unused order levels
            ]
            if per_group
            else [(None, frame, theme.text_color or "#333333")]
        )
        lines: list[tuple[str, str]] = []
        for group, rows, color in targets:
            what = "all points" if group is None else f"group {group!r}"
            x = rows["x"].to_numpy(dtype=float)
            y = rows["y"].to_numpy(dtype=float)
            if self._fit_kind == "linear":
                fit = _linear(x, y, self._fit_ci, what)
            else:
                fit = _lowess(x, y, self._fit_frac, what)
            ax.plot(fit.grid, fit.line, color=color, lw=theme.line_width, zorder=3)
            if fit.band is not None:
                ax.fill_between(
                    fit.grid,
                    *fit.band,
                    color=color,
                    alpha=combined_alpha(color, _BAND_ALPHA),
                    lw=0,
                    zorder=1,
                )
            if self._fit_stats:
                prefix = "" if group is None else f"{group}: "
                lines.append((prefix + _equation(fit), color))
        for i, (text, color) in enumerate(lines):
            ax.annotate(
                text,
                xy=(0, 1),
                xycoords="axes fraction",
                xytext=(4, -4 - i * style.sizes.tick * 1.4),
                textcoords="offset points",
                va="top",
                fontsize=style.sizes.tick,
                color=color,
            )

    def _style_axes(self, ax: Axes, style: Style) -> None:
        theme = style.theme
        grid = theme.grid
        # "value"/"category" follow bars; for points the value axis is y.
        if grid in ("both", "value", "y"):
            ax.yaxis.grid(True)
        if grid in ("both", "category", "x"):
            ax.xaxis.grid(True)
        if theme.value_axis_side == "right":
            ax.yaxis.tick_right()
            ax.yaxis.set_label_position("right")
        visible = set(theme.spines or ())
        for side, spine in ax.spines.items():
            spine.set_visible(side in visible)

    def _legend_entries(
        self,
        ax: Axes,
        style: Style,
        groups: list[Any],
        colors: dict[Any, str],
        shapes: dict[Any, str],
    ) -> None:
        points = self._points
        theme = style.theme
        base = float(theme.marker_size or 5.0)

        def proxy(label: Any, color: Any, marker: str | None, area: float) -> None:
            ax.scatter(
                [],
                [],
                s=area,
                color=color,
                alpha=combined_alpha(color, theme.marker_alpha),
                label=str(label),
                **_marker_style(theme, marker),
            )

        frame = points.frame
        combined = (
            "hue" in frame and "style" in frame and frame["hue"].equals(frame["style"])
        )
        n = len(groups) if points.hue_order is not None else 0
        if shapes:
            if combined:
                for group in groups:
                    proxy(group, colors[group], shapes[group], base**2)
            else:
                if points.hue_order is not None:
                    for group in groups:
                        proxy(group, colors[group], None, base**2)
                for value, marker in shapes.items():
                    proxy(value, theme.neutral, marker, base**2)
                n += len(shapes)
        if "size" in frame:
            sizes = frame["size"]
            lo, hi = float(sizes.min()), float(sizes.max())
            keys = [lo] if hi == lo else list(np.linspace(lo, hi, 3))
            for value, area in zip(keys, self._areas(keys, base), strict=True):
                proxy(f"{value:.3g}", theme.neutral, None, float(area))
            n += len(keys)
        if n:
            names = [points.hue_name, None if combined else points.style_name]
            names.append(points.size_name)
            title = " / ".join(s for s in names if s)
            self._draw_legend(ax, style, n=n, title=title or None)


def scatter(
    data: Any = None,
    x: Any = None,
    y: Any = None,
    hue: Any = None,
    *,
    size: Any = None,
    style: Any = None,
    hue_order: Sequence[Any] | None = None,
    style_order: Sequence[Any] | None = None,
    missing: DropPolicy = "raise",
) -> ScatterPlot:
    """Scatter plot: one marker per row.

    Args:
        data: DataFrame or dict of columns (with ``x``/``y`` names), or an array
            with two columns. Leave out to pass ``x=`` and ``y=`` as sequences.
        x: Column name for x (or a numeric sequence when ``data`` is omitted).
        y: Column name for y (or a numeric sequence when ``data`` is omitted).
        hue: Column with groups, drawn in different colors.
        size: Numeric column scaling marker area (with a size legend).
        style: Column with groups, drawn in different marker shapes (up to
            8). Can be the same column as ``hue``.
        hue_order: Explicit group order.
        style_order: Explicit order of the ``style`` values (and their shapes).
        missing: "raise" (default) rejects missing/non-finite data; "drop"
            ignores affected observations.

    Example:
        >>> sp.scatter(df, x="age", y="bp", hue="sex").fit("linear")  # doctest: +SKIP
    """
    return ScatterPlot(
        _points(data, x, y, hue, size, hue_order, style, style_order, missing)
    )
