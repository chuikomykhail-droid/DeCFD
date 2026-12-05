"""Surface pressure on the SuperWing wing from one of our ADflow runs.

    python pilot/superwing/wing_cp.py <run>/<condition>/wing_000_surf.plt [condition]

Reads the binary Tecplot surface file that ADflow writes next to each solve (format TDV112,
zones wall / sym / far, nodal data) and draws docs/superwing/wing_cp.png: the pressure
coefficient on the upper surface seen from above, and C_p along the chord at three spanwise
stations. `condition` (default 7) picks Mach and angle of attack for the labels from
docs/superwing/data.json. Needs numpy and matplotlib only.
"""
import json
import os
import struct
import sys

import matplotlib.pyplot as plt
import matplotlib.tri as mtri
import numpy as np
from matplotlib.colors import TwoSlopeNorm

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "orchestrator_py"))
from plot_style import INK, INK_2, NAVY, OLIVE, SIGNED_CMAP, TERRA  # noqa: E402  (also sets the style)

DATA = os.path.join(ROOT, "docs", "superwing", "data.json")
OUT = os.path.join(ROOT, "docs", "superwing", "wing_cp.png")
STATIONS = [(0.2, NAVY, "a"), (0.5, TERRA, "b"), (0.8, OLIVE, "c")]   # fraction of the span


def read_plt(path):
    """Zones of an ADflow surface file as {zone: {variable: array, "conn": quads}}.

    Handles what ADflow writes: FE-quadrilateral zones, nodal float data, no shared or
    passive variables. Connectivity is zero-based.
    """
    with open(path, "rb") as f:
        b = f.read()
    assert b[:8] == b"#!TDV112", b[:8]
    p = [8]

    def take(fmt):
        v = struct.unpack_from(fmt, b, p[0])[0]
        p[0] += struct.calcsize(fmt)
        return v

    def text():
        out = []
        while (c := take("<i")) != 0:
            out.append(chr(c))
        return "".join(out)

    take("<i"), take("<i"), text()                       # byte order, file type, title
    names = [text() for _ in range(take("<i"))]
    zones = []
    while take("<f") != 357.0:                           # zone headers until end-of-header
        z = {"name": text()}
        take("<i"), take("<i"), take("<d"), take("<i")   # parent, strand, time, colour
        z["type"] = take("<i")
        assert take("<i") == 0, "nodal data only"
        take("<i"), take("<i")                           # raw face neighbours, misc. neighbours
        z["npts"], z["nel"] = take("<i"), take("<i")
        take("<i"), take("<i"), take("<i"), take("<i")   # cell dims, no aux data
        zones.append(z)
    out = {}
    for z in zones:
        assert take("<f") == 299.0
        fmts = [take("<i") for _ in names]
        assert take("<i") == 0 and take("<i") == 0, "no passive or shared variables"
        take("<i")                                       # connectivity sharing
        p[0] += 16 * len(names)                          # min and max of each variable
        data = {}
        for name, fm in zip(names, fmts):
            dt = {1: "<f4", 2: "<f8"}[fm]
            data[name] = np.frombuffer(b, dt, z["npts"], p[0]).astype(float)
            p[0] += np.dtype(dt).itemsize * z["npts"]
        data["conn"] = np.frombuffer(b, "<i4", 4 * z["nel"], p[0]).reshape(-1, 4).copy()
        p[0] += 16 * z["nel"]
        out[z["name"]] = data
    assert p[0] == len(b), (p[0], len(b))
    return out


def normals(w):
    """Quad normals (y up) and their sum at each node."""
    P = np.stack([w["CoordinateX"], w["CoordinateY"], w["CoordinateZ"]], 1)
    q = w["conn"]
    n = np.cross(P[q[:, 2]] - P[q[:, 0]], P[q[:, 3]] - P[q[:, 1]])
    nodal = np.zeros_like(P)
    for k in range(4):
        np.add.at(nodal, q[:, k], n)
    return n, nodal


def section(w, nodal, z0):
    """C_p against x/c where the plane z = z0 cuts the wall, as (upper, lower) curves."""
    X, Z, C, q = w["CoordinateX"], w["CoordinateZ"], w["CoefPressure"], w["conn"]
    e = np.unique(np.sort(np.concatenate([q[:, [0, 1]], q[:, [1, 2]], q[:, [2, 3]], q[:, [3, 0]]]), 1), axis=0)
    a, b = e[:, 0], e[:, 1]
    cut = (Z[a] - z0) * (Z[b] - z0) < 0
    a, b = a[cut], b[cut]
    t = (z0 - Z[a]) / (Z[b] - Z[a])
    lerp = lambda V: V[a] + t * (V[b] - V[a])
    x, cp, ny = lerp(X), lerp(C), lerp(nodal[:, 1])
    xc = (x - x.min()) / (x.max() - x.min())
    curves = []
    for side in (ny > 0, ny <= 0):          # split by the surface normal, not the chord line:
        keep = side & (xc < 0.997)          # an aft-loaded section's lower surface rises above it
        o = np.argsort(xc[keep])
        curves.append((xc[keep][o], cp[keep][o]))
    return curves


def fig_wing_cp(w, M, aoa, cond):
    X, Z, C = w["CoordinateX"], w["CoordinateZ"], w["CoefPressure"]
    n, nodal = normals(w)
    up = w["conn"][n[:, 1] > 0]
    s = -Z                                   # span grows from root to tip
    s0, b = s.min(), np.ptp(s)
    T = mtri.Triangulation(s - s0, X, np.concatenate([up[:, [0, 1, 2]], up[:, [0, 2, 3]]]))

    fig = plt.figure(figsize=(11, 5.0))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.25, 1], wspace=0.10,
                          left=0.01, right=0.97, top=0.88, bottom=0.12)
    ax, bx = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])

    norm = TwoSlopeNorm(vcenter=0, vmin=-1.2, vmax=0.6)
    im = ax.tripcolor(T, C, shading="gouraud", cmap=SIGNED_CMAP, norm=norm, rasterized=True)
    ax.tricontour(T, C, levels=np.arange(-1.2, 0.61, 0.1), colors=INK, linewidths=0.3, alpha=0.35)
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_xlim(-0.05, b + 0.05)
    ax.set_ylim(X.max() + 0.05, X.min() - 0.12)          # x grows downstream, drawn downwards

    for eta, col, lab in STATIONS:
        e = eta * b
        here = np.abs(s - s0 - e) < 0.01
        xa, xb = X[here].min(), X[here].max()
        ax.plot([e, e], [xa - 0.03, xb + 0.03], color=col, lw=0.9)
        ax.text(e, xa - 0.05, lab, color=col, ha="center", va="bottom", fontsize=12, style="italic")
        (xu, cu), (xl, cl) = section(w, nodal, -(s0 + e))
        bx.plot(xu, cu, color=col, lw=1.3)
        bx.plot(xl, cl, color=col, lw=0.8, alpha=0.5)
        i = np.searchsorted(xu, 0.27)
        bx.text(0.27, cu[i] - 0.03, lab, color=col, fontsize=12, style="italic", ha="center", va="bottom")
        if lab == "a":
            j = np.searchsorted(xu, 0.42)
            bx.annotate("weak shock", xy=(0.42, cu[j]), xytext=(0.55, -0.95), fontsize=10, color=INK_2,
                        arrowprops=dict(arrowstyle="-", color=INK_2, lw=0.6))

    ax.text(0.0, X.min() - 0.03, "root", ha="left", va="bottom", color=INK_2, fontsize=10)
    ax.text(b, X.max() + 0.04, "tip", ha="right", va="top", color=INK_2, fontsize=10)
    ax.annotate("", xy=(0.70 * b, X.min() + 0.55), xytext=(0.70 * b, X.min() + 0.05),
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=0.9))
    ax.text(0.73 * b, X.min() + 0.3, rf"$M_\infty = {M:.2f}$" + "\n" + rf"$\alpha = {aoa:.1f}^\circ$",
            va="center", fontsize=10.5)
    cax = fig.add_axes([0.05, 0.24, 0.20, 0.028])
    cb = fig.colorbar(im, cax=cax, orientation="horizontal", ticks=[-1.2, -0.8, -0.4, 0, 0.4])
    cb.set_label("$C_p$ on the upper surface", fontsize=10)
    cb.outline.set_linewidth(0.5)
    cb.ax.tick_params(labelsize=9)

    bx.invert_yaxis()
    bx.set_xlabel("$x/c$")
    bx.set_ylabel("$C_p$")
    bx.axhline(0, color=INK_2, lw=0.4)
    bx.set_xlim(-0.02, 1.0)
    bx.text(0.98, 0.04, "thick: upper surface\nthin: lower surface", transform=bx.transAxes,
            ha="right", va="bottom", fontsize=9.5, color=INK_2)
    fig.text(0.02, 0.95, "SuperWing shape 0, ADflow RANS, 3.5 M cells, run on a 16 GB laptop "
             f"(flight condition {cond} of 8)", fontsize=11.5, style="italic", color=INK)
    fig.savefig(OUT, dpi=150)
    plt.close(fig)
    return OUT


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cond = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    with open(DATA, encoding="utf-8") as f:
        c = next(c for c in json.load(f)["pilot"]["conditions"] if c["ic"] == cond)
    print(os.path.relpath(fig_wing_cp(read_plt(sys.argv[1])["wall"], c["M"], c["AoA"], cond), ROOT))


if __name__ == "__main__":
    main()
