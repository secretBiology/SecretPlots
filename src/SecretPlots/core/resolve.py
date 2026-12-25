"""Theme x Preset -> concrete style (sizes, fonts, rcParams)."""

from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from typing import Any, Literal

import matplotlib as mpl
from cycler import cycler

from SecretPlots._config import config
from SecretPlots.core.fonts import GENERIC_FAMILIES, FontChain, FontChoice, resolve_font
from SecretPlots.core.merge import Layer, cascade
from SecretPlots.core.units import Length, to_inches
from SecretPlots.errors import ConstraintAdjustedWarning, LimitExceededWarning, emit
from SecretPlots.presets import Chrome, Preset, Target
from SecretPlots.theme import BASE_THEME, Theme

PLOT_LAYER = "plot (your settings)"


@dataclass(frozen=True)
class Sizes:
    """Resolved text sizes in points."""

    tick: float
    label: float
    title: float
    subtitle: float
    note: float
    panel: float


@dataclass(frozen=True)
class Style:
    """Everything a plot needs to draw itself."""

    kind: str
    preset: Preset
    theme: Theme
    provenance: Mapping[str, str]
    font: FontChoice
    sizes: Sizes
    width: float
    height: float
    adjustments: tuple[str, ...]

    @property
    def figsize(self) -> tuple[float, float]:
        return (self.width, self.height)

    @property
    def target(self) -> Target:
        return self.preset.target

    @property
    def chrome(self) -> Chrome:
        return self.preset.chrome

    def explain(self, field: str) -> str:
        """Where a resolved value came from, e.g. ``explain("font_family")``."""
        if field in ("font", "font_family"):
            return f"font = {self.font.family!r}  [{self.font.source}" + (
                ", fallback]" if self.font.is_fallback else "]"
            )
        if field not in self.provenance:
            raise KeyError(f"Unknown style field {field!r}")
        return f"{field} = {getattr(self.theme, field)!r}  [{self.provenance[field]}]"

    def report(self) -> str:
        lines = [
            f"preset: {self.preset.name} ({self.preset.kind})",
            f"size: {self.width:.3f} x {self.height:.3f} in",
            self.explain("font"),
            f"text sizes (pt): tick {self.sizes.tick:.2f}, "
            f"label {self.sizes.label:.2f}, "
            f"title {self.sizes.title:.2f}",
        ]
        if self.preset.parent:
            lines.append(
                "preset inheritance: "
                + " -> ".join(p.name for p in self.preset.lineage())
            )
        lines += [
            f"{k} = {getattr(self.theme, k)!r} <- {v}"
            for k, v in self.provenance.items()
        ]
        lines += [f"adjusted: {a}" for a in self.adjustments]
        return "\n".join(lines)

    def rc_context(self) -> AbstractContextManager[None]:
        """Context in which plots are drawn and saved."""
        return mpl.rc_context(self.rc())  # type: ignore[arg-type]

    def rc(self) -> dict[str, Any]:
        """rcParams for :func:`matplotlib.rc_context` while drawing and saving."""
        t, s = self.theme, self.sizes
        spines = set(t.spines or ())
        rc: dict[str, Any] = {
            "font.family": [self.font.family],
            "font.size": s.tick,
            "axes.labelsize": s.label,
            "axes.titlesize": s.title,
            "axes.titleweight": t.title_weight,
            "axes.titlelocation": self.chrome.title_align,
            "xtick.labelsize": s.tick,
            "ytick.labelsize": s.tick,
            "legend.fontsize": s.tick,
            "legend.title_fontsize": s.tick,
            "legend.frameon": t.legend_frame,
            "text.color": t.text_color,
            "axes.labelcolor": t.text_color,
            "axes.titlecolor": t.text_color,
            "xtick.color": t.axis_color,
            "ytick.color": t.axis_color,
            "xtick.labelcolor": t.text_color,
            "ytick.labelcolor": t.text_color,
            "axes.edgecolor": t.axis_color,
            "axes.linewidth": t.axis_line_width,
            "lines.linewidth": t.line_width,
            "xtick.major.width": t.axis_line_width,
            "ytick.major.width": t.axis_line_width,
            "xtick.major.size": t.tick_length,
            "ytick.major.size": t.tick_length,
            "axes.facecolor": t.axes_background,
            "figure.facecolor": t.background,
            "savefig.facecolor": t.background,
            "axes.grid": False,
            "axes.axisbelow": True,
            "grid.color": t.grid_color,
            "grid.linewidth": t.grid_width,
            "grid.linestyle": t.grid_style,
            "axes.prop_cycle": cycler(color=list(t.palette or ())),
            "figure.dpi": 100,
            "savefig.dpi": self.target.dpi,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "svg.fonttype": "none",
        }
        for side in ("left", "right", "top", "bottom"):
            rc[f"axes.spines.{side}"] = side in spines
        return rc


def _body_sizes(theme: Theme, base: float) -> dict[str, float]:
    return {
        "tick": base,
        **{name: base * (getattr(theme, f) or 1) for name, f in _SCALED.items()},
    }


def _fit_sizes(
    theme: Theme,
    preset: Preset,
    provenance: Mapping[str, str],
    adjustments: list[str],
    *,
    text_factor: float = 1.0,
    inherited: Theme | None = None,
) -> Sizes:
    """Text sizes within the preset's limits.

    ``inherited`` is the theme without the plot's own settings. When the plot
    sets only some scales, every other size is fitted as if it had set none,
    and each explicit scale then multiplies the fitted body text.
    """
    base = float(theme.font_size or 0) * text_factor
    if text_factor != 1.0:
        adjustments.append(f"text scaled x{text_factor:.2f} with width (scale_text)")
    body = _body_sizes(theme, base)
    requested = [
        f"{f}={getattr(theme, f):g}"
        for f in _TEXT_FIELDS
        if provenance.get(f) == PLOT_LAYER
    ]
    if text_factor != 1.0:
        requested.append(f"scale_text (x{text_factor:.2f})")
    whole = text_factor != 1.0 or provenance.get("font_size") == PLOT_LAYER
    if not requested or config.enforce_limits:
        body = _clamp_sizes(body, preset, requested, adjustments)
    elif whole or inherited is None:
        _keep_sizes(body, preset, requested, adjustments)
    else:
        body = _clamp_sizes(_body_sizes(inherited, base), preset, [], adjustments)
        for name, field in _SCALED.items():
            if provenance.get(field) == PLOT_LAYER:
                body[name] = body["tick"] * (getattr(theme, field) or 1)
        _keep_sizes(body, preset, requested, adjustments)
    panel = preset.chrome.panel_label_size or body["title"]
    return Sizes(panel=panel, **body)


_TEXT_FIELDS = (
    "font_size",
    "label_scale",
    "title_scale",
    "subtitle_scale",
    "note_scale",
)
#: size -> the theme field that scales it relative to the body text.
_SCALED = {
    "label": "label_scale",
    "title": "title_scale",
    "subtitle": "subtitle_scale",
    "note": "note_scale",
}


def _keep_sizes(
    body: dict[str, float],
    preset: Preset,
    requested: list[str],
    adjustments: list[str],
) -> None:
    """Explicit text settings win; only report which limits they break."""
    t = preset.target
    low, high = min(body.values()), max(body.values())
    too_big = t.max_font_size is not None and high > t.max_font_size + 1e-9
    too_small = t.min_font_size is not None and low < t.min_font_size - 1e-9
    if too_big or too_small:
        allowed = " to ".join(
            f"{v:g} pt" for v in (t.min_font_size, t.max_font_size) if v is not None
        )
        broken = [f"text {low:.3g}-{high:.3g} pt, {preset.name} allows {allowed}"]
        _report_kept(", ".join(requested), preset, broken, adjustments, stacklevel=6)
    for name, size in body.items():
        body[name] = round(size, 2)


def _clamp_sizes(
    body: dict[str, float],
    preset: Preset,
    requested: list[str],
    adjustments: list[str],
) -> dict[str, float]:
    """Fit sizes into the preset's range, keeping their proportions if possible."""
    t = preset.target
    limited: list[str] = []
    largest = max(body.values())
    if t.max_font_size is not None and largest > t.max_font_size:
        factor = t.max_font_size / largest
        body = {k: v * factor for k, v in body.items()}
        limited.append(
            f"text scaled by {factor:.2f} so the largest text is "
            f"{t.max_font_size:g} pt ({preset.name} maximum)"
        )
    if t.min_font_size is not None:
        too_small = [k for k, v in body.items() if v < t.min_font_size - 1e-9]
        if too_small:
            body = {k: max(v, t.min_font_size) for k, v in body.items()}
            limited.append(
                f"{', '.join(too_small)} text raised to {t.min_font_size:g} pt "
                f"({preset.name} minimum)"
            )
    adjustments.extend(limited)
    # Round to 0.01 pt and re-clamp so float noise never exceeds a limit.
    low = t.min_font_size if t.min_font_size is not None else 0.0
    high = t.max_font_size if t.max_font_size is not None else float("inf")
    body = {k: min(max(round(v, 2), low), high) for k, v in body.items()}
    if limited and requested:
        emit(
            ConstraintAdjustedWarning,
            f"{', '.join(requested)} adjusted for preset {preset.name!r}: "
            + "; ".join(limited),
            stacklevel=6,
        )
    return body


def _report_kept(
    what: str,
    preset: Preset,
    broken: list[str],
    adjustments: list[str],
    *,
    stacklevel: int,
) -> None:
    detail = "; ".join(broken)
    adjustments.append(f"kept your {what} despite {preset.name} limits: {detail}")
    emit(
        LimitExceededWarning,
        f"{what} breaks preset {preset.name!r} limits ({detail}); kept because "
        "you set it. Set SecretPlots.config.enforce_limits = True to apply "
        "the limits instead.",
        stacklevel=stacklevel + 1,
    )


def _fit_lines(
    theme: Theme, preset: Preset, provenance: Mapping[str, str], adjustments: list[str]
) -> Theme:
    minimum = preset.target.min_line_width
    if minimum is None:
        return theme
    too_thin = [
        name
        for name in ("line_width", "axis_line_width", "grid_width")
        if (value := getattr(theme, name)) is not None and 0 < value < minimum
    ]
    explicit = [n for n in too_thin if provenance.get(n) == PLOT_LAYER]
    if explicit and not config.enforce_limits:
        broken = [
            f"{n} {getattr(theme, n):g} pt < {minimum:g} pt minimum" for n in explicit
        ]
        _report_kept(", ".join(explicit), preset, broken, adjustments, stacklevel=5)
        too_thin = [n for n in too_thin if n not in explicit]
        explicit = []
    if not too_thin:
        return theme
    adjustments.append(
        f"{', '.join(too_thin)} raised to {minimum:g} pt ({preset.name} minimum)"
    )
    if explicit:
        emit(
            ConstraintAdjustedWarning,
            f"{', '.join(explicit)} raised to {minimum:g} pt "
            f"for preset {preset.name!r}",
            stacklevel=5,
        )
    changes: dict[str, Any] = dict.fromkeys(too_thin, minimum)
    return replace(theme, **changes)


def checked_size(
    style: Style, what: str, value: float, kind: Literal["font", "line"]
) -> float:
    """A size passed to one plot method (``.legend(fontsize=)``,
    ``linewidth=``...), held to the preset's limits like theme fields are.

    Kept with a :class:`LimitExceededWarning`, or moved into range with a
    :class:`ConstraintAdjustedWarning` when ``config.enforce_limits`` is on.
    A line width of 0 (no line) is always allowed.
    """
    t = style.target
    if kind == "font":
        low, high = t.min_font_size, t.max_font_size
    else:
        low, high = t.min_line_width, None
        if value == 0:
            return value
    if (low is None or value >= low - 1e-9) and (high is None or value <= high + 1e-9):
        return value
    if low is not None and high is not None:
        limits = f"{low:g}-{high:g} pt"
    elif low is not None:
        limits = f"at least {low:g} pt"
    else:
        limits = f"at most {high:g} pt"
    name = style.preset.name
    if config.enforce_limits:
        fixed = max(value, low) if low is not None else value
        fixed = min(fixed, high) if high is not None else fixed
        emit(
            ConstraintAdjustedWarning,
            f"{what} {value:g} pt changed to {fixed:g} pt: preset {name!r} "
            f"requires {limits}, and config.enforce_limits is on.",
            stacklevel=6,
        )
        return fixed
    emit(
        LimitExceededWarning,
        f"{what} {value:g} pt breaks preset {name!r} limits ({limits}); kept "
        "because you set it. Set SecretPlots.config.enforce_limits = True to "
        "apply the limits instead.",
        stacklevel=6,
    )
    return value


def resolve(
    kind: str,
    *,
    preset: Preset,
    theme: Theme,
    overrides: Theme | None = None,
    width: Length | None = None,
    height: Length | None = None,
    scale_text: bool = False,
) -> Style:
    """Combine layers (highest priority first): plot overrides, preset per-plot
    section, preset theme, the active theme, then the base ``"secret"`` theme.

    With ``scale_text``, text grows or shrinks in proportion to the width relative
    to the preset's default width, before the preset's limits are applied.
    """
    layers = [
        Layer(PLOT_LAYER, overrides or Theme()),
        *(
            Layer(f"preset {p.name!r} [plots.{kind}]", p.plot_theme(kind))
            for p in preset.lineage()
        ),
        *(Layer(f"preset {p.name!r}", p.theme) for p in preset.lineage()),
        Layer(f"theme {theme.name!r}", theme),
        Layer(f"theme {BASE_THEME.name!r} (base)", BASE_THEME),
    ]
    merged = cascade(layers)
    adjustments: list[str] = []

    chains = [
        FontChain(layer.name, layer.theme.font_family, layer.theme.font_generic)
        for layer in layers
        if layer.theme.font_family
    ]
    plot_theme = layers[0].theme
    if plot_theme.font_generic and not plot_theme.font_family:
        # A generic family alone on the plot means "use a font of this kind".
        families = GENERIC_FAMILIES[plot_theme.font_generic]
        chains.insert(0, FontChain(PLOT_LAYER, families, plot_theme.font_generic))
    required = preset.target.font_generic
    if chains and chains[0].source == PLOT_LAYER and not config.enforce_limits:
        forced = chains[0]
        chains[0] = replace(forced, forced=True)
        if required and forced.generic not in (None, required):
            _report_kept(
                f"font_generic={forced.generic!r}",
                preset,
                [f"requires {required}"],
                adjustments,
                stacklevel=4,
            )
    font = resolve_font(chains, required_generic=required)

    target = preset.target
    w = target.width(width)
    h = (
        to_inches(height, px_per_inch=target.px_per_inch)
        if height is not None
        else w * target.aspect
    )
    if (
        target.max_height is not None
        and h > target.max_height
        and height is not None
        and not config.enforce_limits
    ):
        broken = [f"{h:.2f} in > {target.max_height:.2f} in maximum"]
        _report_kept("height", preset, broken, adjustments, stacklevel=4)
    elif target.max_height is not None and h > target.max_height:
        adjustments.append(
            f"height {h:.2f} in reduced to {preset.name} maximum "
            f"{target.max_height:.2f} in"
        )
        if height is not None:
            emit(
                ConstraintAdjustedWarning,
                f"height reduced to {target.max_height:.2f} in, the maximum for "
                f"preset {preset.name!r}",
                stacklevel=4,
            )
        h = target.max_height

    text_factor = w / target.width() if scale_text else 1.0
    resolved = _fit_lines(merged.theme, preset, merged.provenance, adjustments)
    scales_set = any(merged.provenance.get(f) == PLOT_LAYER for f in _SCALED.values())
    sizes = _fit_sizes(
        resolved,
        preset,
        merged.provenance,
        adjustments,
        text_factor=text_factor,
        inherited=cascade(layers[1:]).theme if scales_set else None,
    )

    return Style(
        kind=kind,
        preset=preset,
        theme=resolved,
        provenance=merged.provenance,
        font=font,
        sizes=sizes,
        width=w,
        height=h,
        adjustments=tuple(adjustments),
    )
