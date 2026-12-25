"""SecretPlots: easy, publication-ready plots in your own visual design.

>>> import SecretPlots as sp
>>> sp.use(preset="nature")                                   # doctest: +SKIP
>>> sp.bar(df, x="gene", y="tpm", error="sd").save("fig1.pdf")  # doctest: +SKIP
"""

from SecretPlots import fonts, presets
from SecretPlots._config import config
from SecretPlots._panels import PanelFigure, panels
from SecretPlots._version import __version__
from SecretPlots.core.colors import colormaps
from SecretPlots.core.missing import DropPolicy, MissingPolicy
from SecretPlots.core.plot import Plot
from SecretPlots.core.state import reset, use
from SecretPlots.errors import (
    ColormapWarning,
    ConstraintAdjustedWarning,
    DataShapeError,
    FontFallbackWarning,
    FormatWarning,
    LabelsHiddenWarning,
    LimitExceededWarning,
    PaletteExtendedWarning,
    PolicyWarning,
    PresetError,
    PresetNotFoundError,
    SecretPlotsError,
    SecretPlotsWarning,
    SmallSampleWarning,
)
from SecretPlots.plots.area import FillBetweenPlot, area, fill_between
from SecretPlots.plots.bar import BarPlot, bar
from SecretPlots.plots.box import BoxPlot, box, boxplot
from SecretPlots.plots.decision import DecisionCurvePlot, dca, decision_curve
from SecretPlots.plots.forest import ForestPlot, forest
from SecretPlots.plots.heatmap import HeatmapPlot, heatmap
from SecretPlots.plots.histogram import HistogramPlot, hist, histogram
from SecretPlots.plots.line import LinePlot, line, plot
from SecretPlots.plots.scatter import ScatterPlot, scatter
from SecretPlots.plots.survival import SurvivalPlot, survival
from SecretPlots.plots.violin import RaincloudPlot, ViolinPlot, raincloud, violin
from SecretPlots.theme import (
    Theme,
    get_theme,
    list_themes,
    register_theme,
    theme_options,
)

__all__ = [
    "BarPlot",
    "BoxPlot",
    "ColormapWarning",
    "ConstraintAdjustedWarning",
    "DataShapeError",
    "DecisionCurvePlot",
    "DropPolicy",
    "FillBetweenPlot",
    "FontFallbackWarning",
    "ForestPlot",
    "FormatWarning",
    "HeatmapPlot",
    "HistogramPlot",
    "LabelsHiddenWarning",
    "LimitExceededWarning",
    "LinePlot",
    "MissingPolicy",
    "PaletteExtendedWarning",
    "PanelFigure",
    "Plot",
    "PolicyWarning",
    "PresetError",
    "PresetNotFoundError",
    "RaincloudPlot",
    "ScatterPlot",
    "SecretPlotsError",
    "SecretPlotsWarning",
    "SmallSampleWarning",
    "SurvivalPlot",
    "Theme",
    "ViolinPlot",
    "__version__",
    "area",
    "bar",
    "box",
    "boxplot",
    "colormaps",
    "config",
    "dca",
    "decision_curve",
    "fill_between",
    "fonts",
    "forest",
    "get_theme",
    "heatmap",
    "hist",
    "histogram",
    "line",
    "list_themes",
    "panels",
    "plot",
    "presets",
    "raincloud",
    "register_theme",
    "reset",
    "scatter",
    "survival",
    "theme_options",
    "use",
    "violin",
]
