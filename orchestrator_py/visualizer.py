"""Flow fields: storage and the per-generation frame (one panel: speed field + body)."""
import os

import matplotlib.pyplot as plt
import numpy as np

import plot_style as ps
from plot_style import BODY, INK, INK_2, SIGNED_CMAP, SPEED_CMAP

U_IN = 0.1
SPEED_MAX = 0.15     # fixed colour scale so frames are comparable across generations
SPEED_LABEL = r"$|\mathbf{u}|\,/\,U_\infty$"


# ------------------------------------------------------------------------------ field storage
def csv_to_npz(ux_csv, uy_csv, npz_path):
    """Pack the worker's u_x / u_y CSVs (rows top to bottom) into one compressed file."""
    ux = np.loadtxt(ux_csv, delimiter=",", dtype=np.float32)
    uy = np.loadtxt(uy_csv, delimiter=",", dtype=np.float32)
    np.savez_compressed(npz_path, ux=ux, uy=uy)
    os.remove(ux_csv)
    os.remove(uy_csv)
    return npz_path


def load_field(npz_path):
    with np.load(npz_path) as f:
        return f["ux"], f["uy"]


def draw_speed(ax, ux, uy, x0=60, streamlines=False):
    """Speed field with the body filled, cropped to x >= x0 (the inlet region is empty)."""
    speed = np.hypot(ux, uy)
    solid = speed == 0.0  # the worker writes exactly 0 inside the body
    ny, nx = speed.shape
    sl = (slice(None), slice(x0, nx))
    extent = (x0 - 0.5, nx - 0.5, ny - 0.5, -0.5)
    im = ax.imshow(np.ma.masked_where(solid[sl], speed[sl]), cmap=SPEED_CMAP, vmin=0, vmax=SPEED_MAX,
                   origin="upper", extent=extent, interpolation="bilinear")
    ax.contour(np.arange(x0, nx), np.arange(ny), solid[sl], levels=[0.5], colors=INK, linewidths=0.7)
    if streamlines:
        X, Y = np.meshgrid(np.arange(x0, nx), np.arange(ny))
        u, v = np.where(solid, 0, ux)[sl], np.where(solid, 0, -uy)[sl]   # rows run downward
        ax.streamplot(X, Y, u, v, color=INK_2, linewidth=0.45, density=1.5, arrowsize=0.45, arrowstyle="-|>")
        ax.set_xlim(x0 - 0.5, nx - 0.5)
        ax.set_ylim(ny - 0.5, -0.5)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.tick_params(which="both", top=False, right=False)
    return im


def speed_colorbar(fig, im, ax, **kw):
    cb = fig.colorbar(im, ax=ax, fraction=kw.pop("fraction", 0.022), pad=kw.pop("pad", 0.012), **kw)
    ticks = np.arange(0, SPEED_MAX + 1e-9, 0.05)
    cb.set_ticks(ticks)
    cb.set_ticklabels([f"{t / U_IN:.1f}" for t in ticks])
    cb.set_label(SPEED_LABEL)
    cb.outline.set_linewidth(0.6)
    cb.ax.tick_params(direction="in", length=3, width=0.5, right=True, left=False)
    cb.ax.minorticks_off()
    return cb


# ------------------------------------------------------------------------------ frames
class Visualizer:
    def __init__(self, frames_dir):
        self.frames_dir = frames_dir
        os.makedirs(self.frames_dir, exist_ok=True)

    def render_field(self, gen, ld, field_path):
        """One frame per generation: the best shape's flow field. Returns the image path."""
        fig, ax = plt.subplots(figsize=(9, 3.5))
        if field_path and os.path.exists(field_path):
            im = draw_speed(ax, *load_field(field_path))
            speed_colorbar(fig, im, ax)
        else:
            ax.text(0.5, 0.5, "flow field not available", ha="center", va="center", transform=ax.transAxes,
                    color=INK_2)
            ax.set_axis_off()
        ax.set_title(f"generation {gen}", loc="left", fontsize=12, style="italic")
        ax.set_title(f"$L/D = {ld:.2f}$", loc="right", fontsize=12)
        fig.tight_layout()
        path = os.path.join(self.frames_dir, f"field_{gen:03d}.png")
        fig.savefig(path, dpi=130, bbox_inches=None)
        plt.close(fig)
        return path


__all__ = ["BODY", "INK", "INK_2", "SIGNED_CMAP", "SPEED_CMAP", "SPEED_LABEL", "SPEED_MAX", "U_IN",
           "Visualizer", "csv_to_npz", "draw_speed", "load_field", "ps", "speed_colorbar"]
