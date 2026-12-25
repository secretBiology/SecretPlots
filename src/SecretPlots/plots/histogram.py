"""Histograms: counts or normalized distributions of one numeric variable, with
optional groups, density curves and reference lines."""

import difflib
import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, Literal, Self

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import is_color_like

from SecretPlots.core.colors import combined_alpha
from SecretPlots.core.data import _order, source_columns
from SecretPlots.core.missing import DropPolicy, handle_missing, numeric_array
from SecretPlots.core.plot import Plot, RefAxis, _RefLine
from SecretPlots.core.resolve import Style
from SecretPlots.core.stats import bandwidth, gaussian_kde
from SecretPlots.errors import DataShapeError, PolicyWarning, SmallSampleWarning, emit

Stat = Literal["count", "frequency", "probability", "percent", "density"]
Multiple = Literal["layer", "stack", "dodge"]
Element = Literal["bars", "step"]
Orient = Literal["v", "h"]
BinRule = Literal["auto", "fd", "sturges", "scott", "rice", "sqrt", "doane"]

_STATS = ("count", "frequency", "probability", "percent", "density")
_STAT_ALIASES = {"proportion": "probability", "fraction": "probability"}
_MULTIPLE = ("layer", "stack", "dodge")
_ELEMENTS = ("bars", "step")
_BIN_RULES = ("auto", "fd", "sturges", "scott", "rice", "sqrt", "doane")
_STAT_LABELS = {
    "count": "Count",
    "frequency": "Count per unit",
    "probability": "Proportion",
    "percent": "Percent",
    "density": "Density",
}
_SPINE_SWAP = {"left": "bottom", "bottom": "left", "right": "top", "top": "right"}
#: Below this many values a histogram's shape mostly reflects the bin choice
#: (Krzywinski & Altman, Nature Methods 11:119, 2014).
SMALL_SAMPLE = 30
_LAYER_ALPHA = 0.5
_STEP_FILL_ALPHA = 0.12
_CURVE_POINTS = 200
_RUG_HEIGHT = 0.035


@dataclass(frozen=True)
class _Samples:
    frame: pd.DataFrame  # column "x" and optionally "hue"
    x_name: str | None
    hue_name: str | None
    hue_order: list[Any] | None


def _name(value: Hashable | None) -> str | None:
    return None if value is None else str(value)


def _samples(
    data: Any,
    x: Any,
    hue: Any,
    hue_order: Sequence[Any] | None,
    missing: DropPolicy = "raise",
) -> _Samples:
    x_name: Hashable | None = None
    hue_name: Hashable | None = None
    if data is None:
        if x is None or isinstance(x, str):
            raise DataShapeError(
                "Pass the data first: sp.histogram(values) or "
                "sp.histogram(df, x='column')"
            )
        frame = pd.DataFrame({"x": np.asarray(x).ravel()})
        if hue is not None:
            if np.ndim(hue) != 1 or len(hue) != len(frame):
                raise DataShapeError("hue= must have one group per value")
            frame["hue"] = pd.Series(hue).array
    elif isinstance(data, Mapping) and x is None and hue is None:
        rows = [
            pd.DataFrame({"x": np.asarray(values, dtype=object).ravel(), "hue": key})
            for key, values in data.items()
        ]
        if not rows:
            raise DataShapeError("No data to plot")
        frame = pd.concat(rows, ignore_index=True)
    elif isinstance(data, pd.Series):
        if x is not None or hue is not None:
            raise DataShapeError("x=/hue= are column names; pass a DataFrame")
        frame = pd.DataFrame({"x": data.to_numpy()})
        x_name = data.name
    elif isinstance(data, pd.DataFrame | Mapping):
        df = pd.DataFrame(data)
        for column in (x, hue):
            if column is not None and column not in df.columns:
                raise DataShapeError(
                    f"Column {column!r} not found. "
                    f"Available: {', '.join(map(str, df.columns))}"
                )
        if x is None:
            if hue is not None:
                raise DataShapeError("Pass x= (the column with the values)")
            numeric = df.select_dtypes("number")
            if numeric.shape[1] == 0:
                raise DataShapeError("DataFrame has no numeric columns to plot")
            if numeric.shape[1] == 1:
                frame = pd.DataFrame({"x": numeric.iloc[:, 0].to_numpy()})
                x_name = numeric.columns[0]
            else:  # wide: one group per column
                frame = pd.DataFrame(
                    {
                        "x": numeric.to_numpy().ravel(order="F"),
                        "hue": np.repeat(numeric.columns, len(numeric)),
                    }
                )
                hue_name = numeric.columns.name
        else:
            frame = pd.DataFrame({"x": df[x].to_numpy()})
            x_name = x
            if hue is not None:
                frame["hue"] = df[hue].to_numpy()
                if isinstance(df[hue].dtype, pd.CategoricalDtype):
                    frame["hue"] = pd.Categorical(
                        frame["hue"], categories=df[hue].cat.categories
                    )
                hue_name = hue
    else:
        if x is not None or hue is not None:
            raise DataShapeError("x=/hue= are column names; pass a DataFrame or dict")
        try:
            arr = numeric_array(data)
        except (TypeError, ValueError):
            raise DataShapeError(
                "Could not read the data as numbers. For groups of different "
                "sizes pass a dict like {'ctrl': [...], 'treated': [...]}."
            ) from None
        if arr.ndim == 1:
            frame = pd.DataFrame({"x": arr})
        elif arr.ndim == 2:  # one group per column
            frame = pd.DataFrame(arr).melt(var_name="hue", value_name="x")
        else:
            raise DataShapeError(f"Expected 1-D or 2-D data, got {arr.ndim}-D")

    try:
        frame["x"] = pd.to_numeric(frame["x"])
    except (TypeError, ValueError):
        raise DataShapeError(f"Values in {x_name or 'x'!r} must be numeric") from None
    frame = handle_missing(
        frame, missing, values=["x"], keys=["hue"] if "hue" in frame else []
    )
    if hue_order is not None and "hue" not in frame:
        raise DataShapeError("hue_order= needs hue= groups")
    return _Samples(
        frame=frame,
        x_name=_name(x_name),
        hue_name=_name(hue_name),
        hue_order=_order(frame["hue"], hue_order, "hue") if "hue" in frame else None,
    )


def _choice(value: object, options: Sequence[str], what: str) -> None:
    if value in options:
        return
    match = difflib.get_close_matches(str(value), options, n=1)
    hint = f" Did you mean {match[0]!r}?" if match else ""
    raise ValueError(
        f"Unknown {what}={value!r}.{hint} Use one of {', '.join(map(repr, options))}."
    )


def _check_stat(stat: str) -> str:
    stat = _STAT_ALIASES.get(stat, stat)
    _choice(stat, _STATS, "stat")
    return stat


class HistogramPlot(Plot):
    """Created by [`histogram`][SecretPlots.histogram]."""

    kind = "histogram"
    _constructor = "histogram"
    _refline_zorder = 4  # above the bars
    _refline_words = ("mean", "median")

    def __init__(
        self,
        samples: _Samples,
        *,
        bins: int | BinRule | Sequence[float] = "auto",
        binwidth: float | None = None,
        binrange: tuple[float, float] | None = None,
        discrete: bool = False,
        stat: Stat = "count",
        common_norm: bool = False,
        cumulative: bool = False,
        multiple: Multiple = "layer",
        element: Element | None = None,
        orient: Orient = "v",
    ) -> None:
        super().__init__()
        stat = _check_stat(stat)  # type: ignore[assignment]
        _choice(multiple, _MULTIPLE, "multiple")
        if element is not None:
            _choice(element, _ELEMENTS, "element")
        _choice(orient, ("v", "h"), "orient")
        if isinstance(bins, str):
            _choice(bins, _BIN_RULES, "bins")
        elif (
            isinstance(bins, int | np.integer)
            and not isinstance(bins, bool)
            and bins < 1
        ):
            raise ValueError("bins must be at least 1")
        if binwidth is not None and binwidth <= 0:
            raise ValueError("binwidth must be positive")
        if binrange is not None and not binrange[0] < binrange[1]:
            raise ValueError("binrange must be (low, high) with low < high")
        if cumulative and stat == "frequency":
            raise ValueError(
                "A cumulative histogram of counts per unit has no clear meaning; "
                "use stat='count', 'probability', 'percent' or 'density'"
            )
        if multiple == "dodge" and element == "step":
            raise ValueError("multiple='dodge' needs element='bars'")
        self._samples = samples
        self._bins = bins
        self._binwidth = binwidth
        self._binrange = binrange
        self._discrete = discrete
        self._stat: str = stat
        self._common_norm = common_norm
        self._cumulative = cumulative
        self._multiple: str = multiple
        self._element = element
        self._orient: str = orient
        self._kde: dict[str, Any] | None = None
        self._fit: str | None = None
        self._rug = False
        self._show_n = False

    # ----------------------------------------------------------------- verbs
    def kde(
        self,
        show: bool = True,
        *,
        bw_adjust: float = 1.0,
        cut: float = 0.0,
        color: str | Mapping[Any, str] | None = None,
    ) -> Self:
        """Overlay a smooth density curve (Gaussian kernel), scaled to match
        the bars' ``stat``.

        Args:
            show: ``False`` removes the curve.
            bw_adjust: Multiplies the automatic bandwidth (Scott's rule on a
                robust spread).
                Smaller follows the data more closely.
            cut: How far past the smallest and largest value to draw the curve,
                in bandwidths. The default 0 keeps it inside the data range, so
                it never suggests impossible values (e.g. negative ages).
            color: Curve color: one color for every curve, or a mapping
                ``{group: color}`` (groups left out keep their default).
                Default: the text color, or each group's color with ``hue``.
        """
        if not (bw_adjust > 0 and math.isfinite(bw_adjust)):
            raise ValueError(f"bw_adjust must be a positive number, got {bw_adjust!r}")
        if not (cut >= 0 and math.isfinite(cut)):
            raise ValueError(f"cut must be 0 or more, got {cut!r}")
        colors = color.values() if isinstance(color, Mapping) else [color]
        bad = [c for c in colors if c is not None and not is_color_like(c)]
        if bad:
            raise ValueError(f"Not a color: {', '.join(map(repr, bad))}")
        if isinstance(color, Mapping):
            unknown = set(color) - set(self._groups)
            if unknown:
                raise DataShapeError(
                    f"kde color for {sorted(map(str, unknown))}: not a group. "
                    f"Groups: {', '.join(map(str, self._groups))}"
                )
        self._kde = (
            {"bw_adjust": bw_adjust, "cut": cut, "color": color} if show else None
        )
        return self._changed()

    def fit(self, dist: Literal["normal"] | None = "normal") -> Self:
        """Overlay a fitted distribution (sample mean and standard deviation).

        Args:
            dist: ``"normal"``, or ``None`` to remove the curve.
        """
        if dist is not None:
            _choice(dist, ("normal",), "dist")
        self._fit = dist
        return self._changed()

    def rug(self, show: bool = True) -> Self:
        """Short ticks at every value along the value axis: shows the individual
        data points, which journals ask for when there are few of them.

        Args:
            show: ``False`` removes the rug.
        """
        self._rug = show
        return self._changed()

    def show_n(self, show: bool = True) -> Self:
        """Print the number of values (per group, in the legend).

        Args:
            show: ``False`` hides it again.
        """
        self._show_n = show
        return self._changed()

    # ------------------------------------------------------------------ data
    @property
    def _groups(self) -> list[Any]:
        return list(self._samples.hue_order or [None])

    def _values(self, group: Any, edges: np.ndarray | None = None) -> np.ndarray:
        """A group's values (``None``: everyone's); with ``edges``, only the
        ones the bins cover."""
        frame = self._samples.frame
        rows = frame if group is None else frame[frame["hue"] == group]
        values = rows["x"].to_numpy(dtype=float)
        if edges is not None:
            values = values[(values >= edges[0]) & (values <= edges[-1])]
        return values

    def _warn_outside(self, edges: np.ndarray) -> None:
        total = len(self._samples.frame)
        outside = total - len(self._values(None, edges))
        if outside:
            emit(
                PolicyWarning,
                f"{outside} of {total} values lie outside the bins "
                f"({edges[0]:g} to {edges[-1]:g}) and are left out: n and the "
                "shares count only the values shown. Widen binrange or the "
                "bin edges to include them.",
                stacklevel=6,
            )

    @property
    def _log(self) -> bool:
        return ("x" if self._orient == "v" else "y") in self._log_axes

    @property
    def bin_edges(self) -> np.ndarray:
        """Bin edges shared by every group (report the bin width in the
        figure legend: the shape of a histogram depends on it)."""
        values = self._samples.frame["x"].to_numpy(dtype=float)
        original_low, original_high = self._binrange or (
            float(values.min()),
            float(values.max()),
        )
        if self._log:
            if (values <= 0).any():
                raise DataShapeError(
                    "A log axis needs positive values; drop values <= 0 first"
                )
            values = np.log10(values)
        low, high = self._binrange or (float(values.min()), float(values.max()))
        if self._log and self._binrange is not None:
            if min(self._binrange) <= 0:
                raise DataShapeError("binrange on a log axis must be positive")
            low, high = math.log10(low), math.log10(high)
        if self._discrete:
            edges = np.arange(math.floor(low) - 0.5, math.ceil(high) + 1.0)
        elif self._binwidth is not None:
            if self._log and self._binwidth <= 1:
                raise ValueError(
                    "On a log axis binwidth is a ratio and must exceed 1; "
                    "use binwidth=2 for doubling bins, or bins=10"
                )
            width = math.log10(self._binwidth) if self._log else self._binwidth
            count = max(1, math.ceil((high - low) / width - 1e-9))
            edges = low + width * np.arange(count + 1)
        elif isinstance(self._bins, str | int | np.integer):
            if high == low:
                low, high = low - 0.5, high + 0.5
            edges = np.histogram_bin_edges(values, self._bins, range=(low, high))
            if (
                isinstance(self._bins, str)
                and not self._log
                and edges[1] - edges[0] < 1
                and np.all(values == np.round(values))
            ):
                # Counts and other whole numbers: a rule that picks bins
                # narrower than 1 leaves empty bins between the values.
                edges = np.linspace(low, high, max(1, math.ceil(high - low)) + 1)
        else:
            edges = np.asarray(self._bins, dtype=float)
            if edges.ndim != 1 or len(edges) < 2 or (np.diff(edges) <= 0).any():
                raise ValueError("bins as edges must be an increasing sequence")
            return edges
        edges = np.asarray(10**edges if self._log else edges, dtype=float)
        # Roundoff during log/exp must never exclude an original endpoint.
        edges[0] = min(edges[0], original_low)
        edges[-1] = max(edges[-1], original_high)
        return edges

    def _heights(self, edges: np.ndarray) -> dict[Any, tuple[np.ndarray, int]]:
        """``stat`` value per bin and the number of binned values, per group.

        Values outside the bins (a narrower ``binrange`` or explicit edges)
        count nowhere, so probabilities still sum to 1 and density has area 1.
        """
        total = len(self._values(None, edges))
        widths = np.diff(edges)
        result = {}
        for group in self._groups:
            values = self._values(group, edges)
            counts = np.histogram(values, edges)[0].astype(float)
            norm = (total if self._common_norm else len(values)) or 1  # empty group
            if self._cumulative:
                counts = np.cumsum(counts)
            heights = {
                "count": counts,
                "frequency": counts / widths,
                "probability": counts / norm,
                "percent": 100 * counts / norm,
                "density": counts / norm
                if self._cumulative
                else counts / norm / widths,
            }[self._stat]
            result[group] = (heights, len(values))
        return result

    def source_data(self) -> pd.DataFrame:
        """The plotted numbers, one row per bin and group (for a journal's
        source-data file). Generated columns that clash with your column
        names get a ``_computed`` suffix."""
        edges = self.bin_edges
        self._warn_outside(edges)
        stat = f"cumulative_{self._stat}" if self._cumulative else self._stat
        # A count histogram's heights are the counts: one column, not two.
        count_col = "count"
        spec: list[tuple[Hashable, bool]] = [
            ("bin_start", False),
            ("bin_end", False),
            (count_col, False),
            *([] if stat == count_col else [(stat, False)]),
            ("n", False),
        ]
        hue = self._samples.hue_name
        grouped = False
        rows = []
        for group, (heights, n) in self._heights(edges).items():
            counts = np.histogram(self._values(group), edges)[0]
            columns: list[Any] = [
                edges[:-1],
                edges[1:],
                np.cumsum(counts) if self._cumulative else counts,
                *([] if stat == count_col else [heights]),
                np.full(len(heights), n),
            ]
            if group is not None:
                grouped = True
                columns.insert(0, np.full(len(heights), group, dtype=object))
            rows.append(pd.DataFrame(dict(enumerate(columns))))
        if grouped:
            spec.insert(0, (hue or "group", hue is not None))
        table = pd.concat(rows, ignore_index=True)
        return table.set_axis(source_columns(spec), axis=1)

    def _stat_label(self) -> str:
        label = _STAT_LABELS[self._stat]
        if self._cumulative:
            return (
                "Cumulative proportion"
                if self._stat == "density"
                else (f"Cumulative {label.lower()}")
            )
        return label

    # --------------------------------------------------------------- drawing
    def _default_labels(self) -> dict[str, str | None]:
        value, stat = self._samples.x_name, self._stat_label()
        return (
            {"x": value, "y": stat} if self._orient == "v" else {"x": stat, "y": value}
        )

    def _draw(self, ax: Axes, style: Style) -> None:
        theme = style.theme
        groups = self._groups
        grouped = self._samples.hue_order is not None
        colors = self._group_colors(style, groups, grouped=grouped)
        edges = self.bin_edges
        self._warn_outside(edges)
        heights = self._heights(edges)
        vertical = self._orient == "v"
        multiple = self._multiple if grouped else "layer"
        element = self._element or (
            "step" if grouped and multiple == "layer" else "bars"
        )
        if multiple == "dodge" and element == "step":
            raise ValueError("multiple='dodge' needs element='bars'")
        if self._kde is not None and multiple == "stack":
            raise ValueError("Density curves are not stacked; use multiple='layer'")

        small = [g for g in groups if 0 < heights[g][1] < SMALL_SAMPLE]
        if small and not self._rug:
            which = "" if not grouped else f" (groups: {', '.join(map(str, small))})"
            emit(
                SmallSampleWarning,
                f"Fewer than {SMALL_SAMPLE} values{which}: the histogram's shape "
                "will mostly reflect the bin choice. Show the individual values "
                "too, e.g. with .rug().",
                stacklevel=5,
            )

        base = np.zeros(len(edges) - 1)
        widths = np.diff(edges)
        for i, group in enumerate(groups):
            values, n = heights[group]
            label = None
            if grouped:
                label = f"{group} (n = {n})" if self._show_n else str(group)
            color = colors[group]
            if element == "step":
                bottom = base if multiple == "stack" else 0
                ax.stairs(
                    values + base if multiple == "stack" else values,
                    edges,
                    baseline=bottom,
                    orientation="vertical" if vertical else "horizontal",
                    color=color,
                    linewidth=theme.line_width,
                    label=label,
                    zorder=3,
                )
                ax.stairs(
                    values + base if multiple == "stack" else values,
                    edges,
                    baseline=bottom,
                    orientation="vertical" if vertical else "horizontal",
                    fill=True,
                    color=color,
                    alpha=combined_alpha(color, _STEP_FILL_ALPHA),
                    linewidth=0,
                    zorder=2,
                )
            else:
                if multiple == "dodge":
                    step = widths / len(groups)
                    left, size = edges[:-1] + step * i, step
                else:
                    left, size = edges[:-1], widths
                kwargs: dict[str, Any] = {
                    "color": color,
                    "label": label,
                    "align": "edge",
                    "linewidth": theme.bar_edge_width,
                    "edgecolor": theme.axes_background,
                    "alpha": combined_alpha(
                        color, _LAYER_ALPHA if multiple == "layer" and grouped else None
                    ),
                    "zorder": 2,
                }
                offset = base if multiple == "stack" else 0
                if vertical:
                    ax.bar(left, values, size, bottom=offset, **kwargs)
                else:
                    ax.barh(left, values, size, left=offset, **kwargs)
            if multiple == "stack":
                base = base + values

        if self._kde is not None or self._fit is not None:
            self._draw_curves(ax, style, colors, edges, heights)
        if self._rug:
            self._draw_rug(ax, style, colors)
        self._style_axes(ax, style, edges)
        if grouped:
            self._draw_legend(ax, style, n=len(groups), title=self._samples.hue_name)
        elif self._show_n:
            ax.annotate(
                f"n = {heights[None][1]}",
                xy=(1, 1),
                xycoords="axes fraction",
                xytext=(-2, -2),
                textcoords="offset points",
                ha="right",
                va="top",
                fontsize=style.sizes.tick,
                color=theme.text_color,
            )

    def _scale(self, n: int, edges: np.ndarray, *, log: bool = False) -> float:
        """Factor turning a probability density into the bars' ``stat``.

        With ``log``, the density is per log10 unit; ``"density"`` and
        ``"frequency"`` (per linear unit) must then be converted by the caller.
        """
        total = len(self._values(None, edges))
        share = n / total if self._common_norm else 1.0
        widths = np.diff(np.log10(edges) if log else edges)
        width = float(np.mean(widths))
        if (
            not self._cumulative
            and self._stat in ("count", "probability", "percent")
            and not np.allclose(widths, width, rtol=1e-9, atol=0)
        ):
            raise DataShapeError(
                f"A curve can't be drawn on stat='{self._stat}' with unequal bin "
                f"widths: a bar's {self._stat} grows with its width, so each bin "
                "would need a different conversion and no single curve matches "
                "them all. Use stat='density' or stat='frequency' (per unit "
                "width), or equal-width bins."
            )
        if self._cumulative:
            return {"count": n, "probability": share, "percent": 100 * share}.get(
                self._stat, share
            )
        return {
            "count": n * width,
            "frequency": float(n),
            "probability": share * width,
            "percent": 100 * share * width,
            "density": share,
        }[self._stat]

    def _draw_curves(
        self,
        ax: Axes,
        style: Style,
        colors: dict[Any, str],
        edges: np.ndarray,
        heights: dict[Any, tuple[np.ndarray, int]],
    ) -> None:
        theme = style.theme
        grouped = self._samples.hue_order is not None
        for group in self._groups:
            values = self._values(group, edges)
            n = heights[group][1]
            if n == 0:
                continue  # a level of hue_order without data
            color = colors[group] if grouped else (theme.text_color or "#333333")
            curves: list[tuple[np.ndarray, np.ndarray, str, str]] = []
            if self._kde is not None:
                if n < 2:
                    raise DataShapeError(
                        f"A density curve needs at least 2 values{_of(group)}"
                    )
                # On a log axis the bins are even in log10 units, so the
                # kernel works there too.
                t = np.log10(values) if self._log else values
                bw = bandwidth(t, self._kde["bw_adjust"])
                pad = self._kde["cut"] * bw
                grid = np.linspace(t.min() - pad, t.max() + pad, _CURVE_POINTS)
                curve = gaussian_kde(t, grid, bw, cumulative=self._cumulative)
                if self._log:
                    grid = 10**grid
                    if self._stat in ("density", "frequency") and not self._cumulative:
                        curve = curve / (grid * math.log(10))  # per linear unit
                own = self._kde["color"]
                if isinstance(own, Mapping):
                    own = own.get(group)
                ys = curve * self._scale(n, edges, log=self._log)
                curves.append((grid, ys, "-", own or color))
            if self._fit == "normal":
                if n < 2 or np.ptp(values) == 0:
                    raise DataShapeError(
                        f"A normal fit needs at least 2 different values{_of(group)}"
                    )
                dist = NormalDist(float(values.mean()), float(values.std(ddof=1)))
                grid = np.linspace(edges[0], edges[-1], _CURVE_POINTS)
                at = dist.cdf if self._cumulative else dist.pdf
                ys = np.array([at(v) for v in grid]) * self._scale(n, edges)
                curves.append((grid, ys, "--", color))
            for grid, ys, linestyle, line_color in curves:
                xy = (grid, ys) if self._orient == "v" else (ys, grid)
                ax.plot(
                    *xy, color=line_color, lw=theme.line_width, ls=linestyle, zorder=4
                )

    def _draw_rug(self, ax: Axes, style: Style, colors: dict[Any, str]) -> None:
        theme = style.theme
        grouped = self._samples.hue_order is not None
        for group in self._groups:
            color = colors[group] if grouped else (theme.text_color or "#333333")
            values = self._values(group)
            if self._orient == "v":
                ax.vlines(
                    values,
                    0,
                    _RUG_HEIGHT,
                    transform=ax.get_xaxis_transform(),
                    color=color,
                    lw=theme.axis_line_width,
                    alpha=combined_alpha(color, 0.7),
                    zorder=5,
                )
            else:
                ax.hlines(
                    values,
                    0,
                    _RUG_HEIGHT,
                    transform=ax.get_yaxis_transform(),
                    color=color,
                    lw=theme.axis_line_width,
                    alpha=combined_alpha(color, 0.7),
                    zorder=5,
                )

    def _refline_axis(self) -> RefAxis:
        return "x" if self._orient == "v" else "y"

    def _refline_items(
        self, ref: _RefLine, axis: RefAxis, style: Style
    ) -> list[tuple[Any, str | None, str]]:
        """``"mean"``/``"median"`` draw one line per group, in its color."""
        if ref.value not in self._refline_words:
            return super()._refline_items(ref, axis, style)
        if axis != self._refline_axis():
            raise DataShapeError(
                f"refline {ref.value!r} lies on the binned axis "
                f"({self._refline_axis()}), not on {axis}"
            )
        grouped = self._samples.hue_order is not None
        colors = self._group_colors(style, self._groups, grouped=grouped)
        items: list[tuple[Any, str | None, str]] = []
        for group in self._groups:
            data = self._values(group)
            center = float(np.mean(data) if ref.value == "mean" else np.median(data))
            color = colors[group] if grouped else None
            items.append((center, color, f"{ref.value} {center:.3g}"))
        return items

    def _style_axes(self, ax: Axes, style: Style, edges: np.ndarray) -> None:
        theme = style.theme
        vertical = self._orient == "v"
        value_axis, count_axis = (
            (ax.xaxis, ax.yaxis) if vertical else (ax.yaxis, ax.xaxis)
        )
        if vertical:
            ax.set_xlim(edges[0], edges[-1])
            ax.margins(y=0.05)
        else:
            ax.set_ylim(edges[0], edges[-1])
            ax.margins(x=0.05)
        if self._discrete and len(edges) <= 25:
            centers = (edges[:-1] + edges[1:]) / 2
            if vertical:
                ax.set_xticks(centers)
            else:
                ax.set_yticks(centers)
        grid = theme.grid
        # "value"/"category" follow bars: the bar height (count) is the value.
        if grid in ("both", "value") or grid == ("y" if vertical else "x"):
            count_axis.grid(True)
        if grid in ("both", "category") or grid == ("x" if vertical else "y"):
            value_axis.grid(True)
        if theme.value_axis_side == "right":
            if vertical:
                ax.yaxis.tick_right()
                ax.yaxis.set_label_position("right")
            else:
                ax.xaxis.tick_top()
                ax.xaxis.set_label_position("top")
        visible: set[str] = set(theme.spines or ())
        if not vertical:
            visible = {_SPINE_SWAP[s] for s in visible}
        for side, spine in ax.spines.items():
            spine.set_visible(side in visible)


def _of(group: Any) -> str:
    return "" if group is None else f" in group {group!r}"


def histogram(
    data: Any = None,
    x: Any = None,
    hue: Any = None,
    *,
    bins: int | BinRule | Sequence[float] = "auto",
    binwidth: float | None = None,
    binrange: tuple[float, float] | None = None,
    discrete: bool = False,
    stat: Stat = "count",
    common_norm: bool = False,
    cumulative: bool = False,
    multiple: Multiple = "layer",
    element: Element | None = None,
    orient: Orient = "v",
    hue_order: Sequence[Any] | None = None,
    missing: DropPolicy = "raise",
) -> HistogramPlot:
    """Histogram of one numeric variable, optionally split into groups.

    Args:
        data: Values (list, array, Series), a DataFrame with ``x=``/``hue=``
            column names, a wide DataFrame or 2-D array (one group per column),
            or a dict ``{group: values}``.
        x: Column with the values (or the values themselves without ``data``).
        hue: Column with groups (or one group per value without ``data``).
        bins: Number of bins, bin edges, or a rule: ``"auto"`` (default),
            ``"fd"`` (Freedman-Diaconis), ``"sturges"``, ``"scott"``, ...
        binwidth: Width in data units; on a log axis a ratio greater than 1
            (e.g. 2 doubles each edge). Overrides ``bins``.
        binrange: ``(low, high)`` range covered by the bins.
        discrete: One bin per integer, centered on it (counts, scores).
        stat: Bar height: ``"count"``, ``"probability"`` (sums to 1),
            ``"percent"`` (sums to 100), ``"density"`` (area 1) or
            ``"frequency"`` (count divided by bin width).
        common_norm: Normalize all groups together instead of each on its own,
            so group sizes show. Ignored for ``stat="count"``.
        cumulative: Running total from left to right.
        multiple: How groups share bins: ``"layer"`` (overlaid), ``"stack"``
            or ``"dodge"`` (side by side).
        element: ``"bars"`` or ``"step"`` (outlines). Default: outlines for
            overlaid groups, which stay readable where they overlap.
        orient: ``"v"`` (bars up) or ``"h"`` (bars to the right).
        hue_order: Explicit group order.
        missing: "raise" (default) rejects missing/non-finite data; "drop"
            ignores affected observations.

    All groups share the same bins.

    Example:
        >>> sp.histogram(df, x="age", hue="sex", stat="density").kde()  # doctest: +SKIP
    """
    return HistogramPlot(
        _samples(data, x, hue, hue_order, missing),
        bins=bins,
        binwidth=binwidth,
        binrange=binrange,
        discrete=discrete,
        stat=stat,
        common_norm=common_norm,
        cumulative=cumulative,
        multiple=multiple,
        element=element,
        orient=orient,
    )


hist = histogram
