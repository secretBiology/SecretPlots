"""Named group styles shared by lines and scatter plots."""

from collections.abc import Mapping
from typing import Any

from matplotlib.colors import is_color_like
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle


def group_styles(
    styles: Mapping[Any, Mapping[str, str]] | None,
) -> tuple[dict[Any, str], dict[Any, str], dict[Any, str]]:
    colors: dict[Any, str] = {}
    markers: dict[Any, str] = {}
    dashes: dict[Any, str] = {}
    for key, props in (styles or {}).items():
        unknown = set(props) - {"color", "marker", "linestyle"}
        if unknown:
            raise ValueError(f"Unknown group style for {key!r}: {sorted(unknown)}")
        if "color" in props:
            color = props["color"]
            if not is_color_like(color):
                raise ValueError(f"Invalid color for {key!r}: {color!r}")
            colors[key] = color
        if "marker" in props:
            MarkerStyle(props["marker"])
            markers[key] = props["marker"]
        if "linestyle" in props:
            Line2D([], [], linestyle=props["linestyle"])  # type: ignore[arg-type]
            dashes[key] = props["linestyle"]
    return colors, markers, dashes
