"""Static figures for the SuperWing pilot, drawn from the page data (docs/superwing/data.json).

    python pilot/superwing/figures.py

Writes docs/superwing/agreement.png (ours vs the cluster, all eight flight conditions) and,
when the page data holds a network job with restart audits, docs/superwing/restart_audit.png.
"""
import json
import os
import sys

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import AutoMinorLocator, FuncFormatter, LogLocator, NullFormatter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "orchestrator_py"))
from plot_style import BAND, CRIMSON, INK, INK_2, NAVY, PAPER, RULE, TERRA  # noqa: E402  (also sets the style)

DATA = os.path.join(ROOT, "docs", "superwing", "data.json")
OUT = os.path.join(ROOT, "docs", "superwing")
CL_TOL, CD_TOL = 1e-3, 1e-4      # set before the runs; 1 drag count = 1e-4


def sci(v):
    """0.00013 -> 1.3\\times10^{-4} for mathtext."""
    m, e = f"{v:.1e}".split("e")
    return rf"10^{{{int(e)}}}" if m == "1.0" else rf"{m}\times10^{{{int(e)}}}"


def fig_agreement(conditions):
    fig, axs = plt.subplots(1, 2, figsize=(8.2, 3.75))
    specs = [("$C_L$", "CL", "ref_CL", 1.0, CL_TOL, "(a)  lift"),
             (r"$C_D$, counts", "CD", "ref_CD", 1e4, CD_TOL, "(b)  drag")]
    for ax, (sym, key, ref, scale, tol, tag) in zip(axs, specs):
        ours = np.array([c[key] for c in conditions]) * scale
        theirs = np.array([c[ref] for c in conditions]) * scale
        lo, hi = min(ours.min(), theirs.min()), max(ours.max(), theirs.max())
        pad = 0.12 * (hi - lo)
        lim = (lo - pad, hi + pad)
        ax.plot(lim, lim, color=INK_2, linewidth=0.6, linestyle=(0, (4, 3)), zorder=1)
        ax.scatter(theirs, ours, s=26, facecolor=NAVY, edgecolor=PAPER, linewidth=0.8, zorder=3)
        ax.set_xlim(lim)
        ax.set_ylim(lim)
        ax.set_aspect("equal")
        ax.set_xlabel(f"{sym}, TU Munich cluster (published)")
        ax.set_ylabel(f"{sym}, DeCFD on a 16 GB laptop")
        ax.set_title(tag, loc="left", fontsize=10.5)
        ax.xaxis.set_minor_locator(AutoMinorLocator())
        ax.yaxis.set_minor_locator(AutoMinorLocator())
        worst = np.abs(ours - theirs).max() / scale
        unit = "" if scale == 1 else " counts"
        worst_txt = f"${sci(worst)}$" if scale == 1 else f"{worst * scale:.2f}"
        tol_txt = f"${sci(tol)}$" if scale == 1 else f"{tol * scale:.0f}"
        ax.text(0.04, 0.96, f"{len(conditions)} flight conditions\nlargest difference {worst_txt}{unit}\n"
                            f"tolerance {tol_txt}{' count' if scale != 1 else ''}",
                transform=ax.transAxes, ha="left", va="top", fontsize=9.5, color=INK, linespacing=1.45)
    fig.tight_layout(w_pad=2.5)
    path = os.path.join(OUT, "agreement.png")
    fig.savefig(path)
    plt.close(fig)
    return path


def fig_restart_audit(report, limit=2.0):
    """Density residual when the verifier restarts the solver from each miner's committed field."""
    tasks = [t for t in report["tasks"] if t.get("audit_kind") == "restart"]
    rows = [t for t in tasks if t.get("restart_first")]
    if not rows:
        return None
    names = {True: "honest miner", False: "stopped early\n(300 of 1,500 cycles)"}
    fig, ax = plt.subplots(figsize=(8.2, 2.4))
    ax.axvspan(0.4, limit, color=BAND, linewidth=0, zorder=0)
    ax.axvline(limit, color=INK_2, linewidth=0.7, linestyle=(0, (4, 3)), zorder=1)
    ax.text(limit * 0.94, -0.42, f"accepted below {limit:g}", ha="right", va="center", fontsize=9, color=INK_2)
    labels = []
    for i, t in enumerate(rows):
        a, b = t["restart_first"]["ResRho"], t["restart_last"]["ResRho"]
        ok = bool(t["audit_ok"])
        color = NAVY if ok else CRIMSON
        ax.annotate("", xy=(b, i), xytext=(a, i),
                    arrowprops=dict(arrowstyle="-|>", color=color, linewidth=0.7, mutation_scale=7, shrinkA=3,
                                    shrinkB=2))
        ax.plot(a, i, "o", color=color, markersize=5.5, zorder=3)
        ax.plot(b, i, "o", markerfacecolor=PAPER, markeredgecolor=color, markersize=5.5, zorder=3)
        verdict = (f"accepted; {t['audit_minutes']:.0f} min, including a one-off\n15-min mesh build by the verifier"
                   if ok else f"caught in {t['audit_minutes']:.0f} min, stake slashed")
        ax.text(max(a, b, limit) * 1.35, i, verdict, ha="left", va="center", fontsize=9.5, color=color, linespacing=1.3)
        labels.append(names[ok])
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(labels)
    ax.set_ylim(len(rows) - 0.25, -0.6)
    ax.set_xscale("log")
    ax.set_xlim(0.4, 400)
    ax.xaxis.set_major_locator(LogLocator(base=10))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_locator(LogLocator(base=10, subs=np.arange(2, 10)))
    ax.xaxis.set_minor_formatter(NullFormatter())
    ax.set_xlabel(r"density residual $\|R_\rho\|$ of the miner's field: at the restart (filled), "
                  r"after 30 cycles (open)")
    ax.tick_params(axis="y", which="both", left=False, right=False)
    path = os.path.join(OUT, "restart_audit.png")
    fig.savefig(path)
    plt.close(fig)
    return path


def main():
    with open(DATA, encoding="utf-8") as f:
        data = json.load(f)
    made = [fig_agreement(data["pilot"]["conditions"])]
    if data.get("network"):
        made.append(fig_restart_audit(data["network"]["report"]))
    for p in made:
        if p:
            print(os.path.relpath(p, ROOT))


if __name__ == "__main__":
    main()
