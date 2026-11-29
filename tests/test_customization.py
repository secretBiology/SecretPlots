"""Public workflows for reusable styling and journal figures."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from matplotlib.colors import to_hex
from matplotlib.font_manager import FontProperties
from matplotlib.markers import MarkerStyle

import SecretPlots as sp


def test_group_identity_survives_filter_reorder_and_copy():
    data = pd.DataFrame({"arm": ["A", "B"] * 2, "x": [0, 0, 1, 1], "y": [1, 2, 3, 4]})
    styles = {"B": {"color": "#115577", "linestyle": ":", "marker": "D"}}
    for rows in (data, data.iloc[::-1], data[data.arm == "B"]):
        args = dict(x="x", y="y", hue="arm")
        line = sp.line(rows, **args).encode_groups(styles).copy()
        handle = next(line for line in line.ax.lines if line.get_label() == "B")
        assert (
            to_hex(handle.get_color()),
            handle.get_marker(),
            handle.get_linestyle(),
        ) == ("#115577", "D", ":")
        points = sp.scatter(rows, **args).encode_groups(styles).copy()
        marker = MarkerStyle("D")
        path = marker.get_path().transformed(marker.get_transform())
        handle = next(c for c in points.ax.collections if c.get_label() == "B")
        np.testing.assert_allclose(handle.get_paths()[0].vertices, path.vertices)
        assert to_hex(handle.get_facecolor()[0]) == "#115577"


@pytest.mark.parametrize(
    "style", [{"size": 18}, {"fontproperties": FontProperties(size=18)}]
)
def test_text_sizes_warn_clamp_and_remain_reusable(style):
    plot = (
        sp.bar([1])
        .preset("nature")
        .labels(y="Response", y_style=style)
        .chrome(note="Measured", note_style=style)
    )
    with pytest.warns(sp.LimitExceededWarning) as warnings:
        assert plot.ax.yaxis.label.get_fontsize() == 18
    assert len(warnings) == 2
    sp.config.enforce_limits = True
    with pytest.warns(sp.ConstraintAdjustedWarning) as warnings:
        fixed = plot.copy().fig
    assert len(warnings) == 2
    assert fixed.axes[0].yaxis.label.get_fontsize() == 7
    assert fixed.texts[0].get_fontsize() == 7
    assert plot.ax.yaxis.label.get_fontsize() == 18


def test_numeric_ticks_preserve_axes_format_and_limits():
    bars = sp.bar({"A": 32, "B": 54}).orient("h").xlim(0, 60)
    fixed = bars.ticks("x", [0, 30, 60, 90]).format_axis("x", suffix=" g")
    assert list(fixed.ax.get_xticks()) == [0, 30, 60, 90]
    assert fixed.ax.get_xlim() == (0, 60)
    assert fixed.ax.get_xticklabels()[1].get_text() == "30 g"
    regular = fixed.copy().ticks("x", every=15)
    assert 45 in regular.ax.get_xticks()
    assert 45 not in fixed.copy().ticks("x").ax.get_xticks()
    with pytest.raises(sp.DataShapeError, match="numeric axis"):
        fixed.copy().ticks("y", every=2).render()
    with pytest.raises(sp.DataShapeError, match="positive"):
        sp.line([1, 10]).log("y").ticks("y", [0, 1]).render()


def test_derived_presets_inherit_constraints_and_report_style_origins(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sp.presets, "_loaded_builtins", sp.presets._loaded_builtins)
    monkeypatch.setattr(sp.presets, "_registry", dict(sp.presets._registry))
    path = tmp_path / "child.toml"
    path.write_text(
        'name="test-house"\nextends="nature"\n[theme]\ngrid="none"\n'
        '[target.widths]\ncustom="110mm"\n[plots.line]\nline_width=2\n'
    )
    parent = sp.presets.register(path, overwrite=True)
    path.write_text('name="test-project"\nextends="test-house"\n[theme]\nmarker="s"\n')
    child = sp.presets.register(path, overwrite=True)
    line = sp.line([1, 2]).preset(child.name)
    assert child.target.width("custom") == pytest.approx(110 / 25.4)
    assert child.target.width("double") == pytest.approx(183 / 25.4)
    assert child.chrome.panel_label_size == 8
    assert not child.official
    assert parent.name in line.explain("line_width")
    assert parent.name in line.explain("grid")
    assert child.name in line.explain("marker")
    assert "test-project -> test-house -> nature" in line.style_report()
    path.write_text('name="test-house"\nextends="test-project"')
    with pytest.raises(sp.PresetError, match="cycle"):
        sp.presets.register(path, overwrite=True)
    assert sp.presets.get(parent.name) is parent


def test_panels_physical_layout_and_export(tmp_path: Path):
    left = sp.bar([1, 2]).chrome(title="Counts", note="Daily totals")
    right = sp.heatmap([[1, 2], [3, 4]])
    original = left.fig
    pair = sp.panels(
        left, right, preset="nature", width="double", height="60mm", gutter="5mm"
    )
    fig = pair.fig
    first, second = fig.subfigs
    assert left.fig is original
    np.testing.assert_allclose(fig.get_size_inches() * 25.4, [183, 60])
    assert (second.bbox.x0 - first.bbox.x1) / fig.dpi * 25.4 == pytest.approx(5)
    letters = [region.texts[0] for region in fig.subfigs]
    assert [t.get_text() for t in letters] == ["a", "b"]
    assert all(t.get_fontsize() == 8 and t.get_fontweight() == "bold" for t in letters)
    assert {t.get_text() for t in first.subfigs[0].texts} == {"Counts", "Daily totals"}
    heat = fig.axes[1]
    cax = heat.child_axes[0]
    assert heat.bbox.x1 < cax.bbox.x0 < cax.bbox.x1 <= second.bbox.x1
    pdf = tmp_path / "pair.pdf"
    pair.save(pdf)
    content = pdf.read_bytes()
    assert content.startswith(b"%PDF")
    assert b"/FontFile2" in content
    with pytest.raises(ValueError, match="gutter"):
        sp.panels(left, right, width="10mm", gutter="10mm")
