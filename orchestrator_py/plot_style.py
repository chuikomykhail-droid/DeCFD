"""One look for every DeCFD figure: an engineering paper, not a dashboard.

Latin Modern (the TeX typeface, docs/fonts, GUST Font License) for text and Computer Modern
for maths; thin black axes with ticks inside on all four sides; muted ink colours on white;
direct labels instead of boxed legends. Importing this module applies the style.
"""
import os

import matplotlib
matplotlib.use("Agg")  # figures go to files; no GUI backend
import matplotlib.pyplot as plt
from cycler import cycler
from matplotlib import font_manager
from matplotlib.colors import LinearSegmentedColormap

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FONT_DIR = os.path.join(ROOT, "docs", "fonts")

INK = "#1b1b1b"       # axes, text, the main series when there is only one
INK_2 = "#5a554d"     # secondary text, outlines, streamlines
NAVY = "#1f3b5a"      # series 1
STEEL = "#8fa9c2"     # series 1, light: populations, totals behind a subset
TERRA = "#b4532a"     # series 2
OLIVE = "#6b7a3a"     # series 3
OCHRE = "#c4922f"     # series 4
CRIMSON = "#9e1b32"   # fraud and failures, always with a text label
RULE = "#e7e3da"      # the occasional reference line or band
BAND = "#efece5"      # tolerance bands
BODY = "#c9c4ba"      # solid bodies in flow fields, bars that are context only
PAPER = "#ffffff"

# Early -> late (generations), light -> dark navy
RAMP = ["#c6d3df", "#9cb3c9", "#6f8fae", "#436a8f", "#1f3b5a"]
# Speed over a 0 .. 1.5 U_inf scale: the free stream (1.0, at 2/3 of the scale) is paper-white,
# the wake (slower) turns terracotta, the flow accelerated over the body turns navy
SPEED_CMAP = LinearSegmentedColormap.from_list(
    "decfd_speed", [(0.0, "#9c4524"), (0.25, "#d68e6b"), (0.5, "#f1d9c9"), (2 / 3, "#faf8f3"),
                    (0.83, "#a9bfd3"), (1.0, "#1f3b5a")]).with_extremes(bad=BODY)
# Signed quantities (vorticity): terracotta <-> paper <-> navy
SIGNED_CMAP = LinearSegmentedColormap.from_list(
    "decfd_signed", ["#173452", "#5c83a6", "#c9d6e2", "#faf8f3", "#ecc9b4", "#c46a43", "#6e2a10"])


def _register_fonts():
    names = []
    if os.path.isdir(FONT_DIR):
        for f in sorted(os.listdir(FONT_DIR)):
            if f.lower().endswith((".otf", ".ttf")):
                path = os.path.join(FONT_DIR, f)
                font_manager.fontManager.addfont(path)
                names.append(font_manager.FontProperties(fname=path).get_name())
    return names


def apply():
    serif = list(dict.fromkeys(_register_fonts() + ["Latin Modern Roman", "CMU Serif", "Times New Roman",
                                                    "STIXGeneral", "DejaVu Serif"]))
    plt.rcParams.update({
        "font.family": "serif", "font.serif": serif, "mathtext.fontset": "cm",
        "font.size": 10.5, "axes.labelsize": 11, "axes.titlesize": 11, "axes.titleweight": "normal",
        "axes.titlelocation": "left", "axes.titlepad": 6, "legend.fontsize": 10, "legend.frameon": False,
        "xtick.labelsize": 10, "ytick.labelsize": 10,
        "text.color": INK, "axes.labelcolor": INK, "axes.edgecolor": INK, "axes.linewidth": 0.7,
        "xtick.color": INK, "ytick.color": INK,
        "xtick.direction": "in", "ytick.direction": "in", "xtick.top": True, "ytick.right": True,
        "xtick.major.size": 4, "ytick.major.size": 4, "xtick.minor.size": 2, "ytick.minor.size": 2,
        "xtick.major.width": 0.6, "ytick.major.width": 0.6, "xtick.minor.width": 0.5, "ytick.minor.width": 0.5,
        "axes.grid": False, "axes.axisbelow": True,
        "axes.prop_cycle": cycler(color=[NAVY, TERRA, OLIVE, OCHRE, INK_2]),
        "lines.linewidth": 1.3, "lines.markersize": 4, "patch.linewidth": 0,
        "figure.facecolor": PAPER, "axes.facecolor": PAPER, "savefig.facecolor": PAPER,
        "figure.dpi": 100, "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.pad_inches": 0.06,
        "image.cmap": "decfd_speed",
    })


def open_frame(ax, ticks_outside=False):
    """Bar charts and categorical axes read better with ticks outside and no top/right ticks."""
    ax.tick_params(top=False, right=False, which="both", direction="out" if ticks_outside else "in")


def label_end(ax, x, y, text, color=INK, dx=6, dy=0, ha="left", **kw):
    """A direct label just beyond a point (usually the last point of a line)."""
    ax.annotate(text, (x, y), xytext=(dx, dy), textcoords="offset points", ha=ha, va="center", color=color, **kw)


for _cmap in (SPEED_CMAP, SIGNED_CMAP):
    if _cmap.name not in matplotlib.colormaps:
        matplotlib.colormaps.register(_cmap)
apply()
