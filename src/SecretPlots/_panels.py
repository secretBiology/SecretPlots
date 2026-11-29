"""Assemble publication panels at their final physical size."""

from os import PathLike
from typing import Any, Self

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from SecretPlots.core import state
from SecretPlots.core.chrome import apply_chrome
from SecretPlots.core.plot import Plot, _save_figure
from SecretPlots.core.resolve import Style, resolve
from SecretPlots.core.units import Length, to_inches
from SecretPlots.presets import get


class PanelFigure:
    """An assembled Matplotlib figure with preset-aware export."""

    def __init__(self, fig: Figure, style: Style) -> None:
        self.fig = fig
        self._style = style

    def save(
        self, path: str | PathLike[str], *, dpi: float | None = None, **kwargs: Any
    ) -> Self:
        """Export the complete figure with the preset's fonts, dpi and formats."""
        _save_figure(self.fig, self._style, path, dpi=dpi, **kwargs)
        return self


def panels(
    left: Plot,
    right: Plot,
    *,
    preset: str | None = None,
    width: Length | None = None,
    height: Length | None = None,
    gutter: Length = "4mm",
) -> PanelFigure:
    """Place two plots side by side, with automatic panel letters.

    Args:
        left: Plot for the first panel.
        right: Plot for the second panel.
        preset: Destination for the whole figure. Defaults to the active preset.
        width: Total width, such as "double" or "183mm".
        height: Total height. Defaults to the preset's aspect ratio times width.
        gutter: Physical gap between the two equal-width panel regions.
    """
    selection = state.current()
    destination = get(preset) if preset is not None else selection.preset_obj()
    style = resolve(
        "panels",
        preset=destination,
        theme=selection.theme_obj(),
        width=selection.width if width is None and preset is None else width,
        height=height,
    )
    gap = to_inches(gutter, px_per_inch=destination.target.px_per_inch)
    panel_width = (style.width - gap) / 2
    if panel_width <= 0:
        raise ValueError("gutter must be smaller than the figure width")
    with style.rc_context():
        fig = Figure(figsize=style.figsize, layout="constrained")
        FigureCanvasAgg(fig)
        # Subfigures reserve a physical gutter independently of axis decorations.
        regions = fig.subfigures(1, 2, wspace=2 * gap / style.width)
        assert isinstance(regions, np.ndarray)
        for plot, region, letter in zip((left, right), regions, "ab", strict=True):
            panel = plot.copy().preset(
                destination.name, width=panel_width, height=style.height
            )
            panel_style = panel.style()
            with panel_style.rc_context():
                region.set_facecolor(panel_style.theme.background)
                label = (
                    letter.upper()
                    if style.chrome.panel_label_case == "upper"
                    else letter
                )
                # Reserve the letter above the panel's own headline, axes and legend.
                region.suptitle(
                    label,
                    x=0.01,
                    ha="left",
                    fontsize=style.sizes.panel,
                    fontweight=style.chrome.panel_label_weight,
                )
                inner = region.subfigures(1, 1)
                fig.draw_without_rendering()
                top, bottom = apply_chrome(inner, panel_style, panel._chrome)
                height_in = inner.bbox.height / fig.dpi
                ratios = [
                    size for size in (top, height_in - top - bottom, bottom) if size > 0
                ]
                rows = inner.add_gridspec(
                    len(ratios),
                    1,
                    height_ratios=ratios,
                    hspace=0,
                )
                ax = inner.add_subplot(rows[int(top > 0)])
                panel._render_into(fig, ax, panel_style, own=False)
        fig.draw_without_rendering()
    return PanelFigure(fig, style)
