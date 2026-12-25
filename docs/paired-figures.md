# Compare a cohort with a filtered panel

This example shows two synthetic response trajectories in the first panel and
the treated measurements alone in the second. The treated group keeps its
orange square in both panels and legends.

```python
import pandas as pd
import SecretPlots as sp

data = pd.DataFrame({
    "Week": [0, 4, 8, 12] * 2,
    "Response": [20, 21, 20, 22, 20, 26, 32, 36],
    "Arm": ["Control"] * 4 + ["Treated"] * 4,
})
styles = {
    "Control": {"color": "#2166AC", "marker": "o", "linestyle": "-"},
    "Treated": {"color": "#B35806", "marker": "s", "linestyle": "--"},
}
axes = dict(x="Week", y="Response", hue="Arm")
trajectory = sp.line(data, **axes).encode_groups(styles).labels(title="Both arms")
observed = (sp.scatter(data.query("Arm == 'Treated'"), **axes)
            .encode_groups(styles).labels(title="Treated observations"))
for plot in (trajectory, observed):
    plot.ticks("x", [0, 4, 8, 12]).ylim(15, 40).ticks("y", every=5)
    plot.legend("inside", loc="upper left", title="")

figure = sp.panels(trajectory, observed, preset="nature",
                   width="double", height="62mm", gutter="5mm")
figure.save("response.pdf")
figure.fig
```
<!-- figure: paired-response -->

![Blue circles and orange squares show both arms at four visits. The second panel retains the orange squares for treated observations.](assets/figures/paired-response.svg)

Keys in the style mapping are hue values. Include all groups you plan to plot.
Omitted properties use the automatic cycle. Scatter uses color and marker,
and line plots also use linestyle. Apply group renaming before mapping styles.

The total width includes the gutter. Each panel receives half the remaining
width. Panel letters take their case, size and weight from the destination
preset. Assembly copies each plot, so you can still use the original for a
slide or notebook. Access the assembled Matplotlib figure through `.fig` or
use `.save()` for the preset's export settings.
