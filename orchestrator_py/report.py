"""Static report for a DeCFD run: what the search found, how it got there, who computed it.

    python orchestrator_py/report.py               # latest run
    python orchestrator_py/report.py <run_dir>     # a specific run
    python orchestrator_py/report.py --no-anim     # skip the start-up animation (it re-runs the worker)
    python orchestrator_py/report.py --frames      # also redraw the per-generation frames (after a style change)

Writes <run_dir>/report/:
  convergence.png   best L/D per generation over the whole population
  shapes.png        best shape at a few generations, overlaid
  before_after.png  flow around the generation-0 winner vs the final winner
  genes.png         how each design parameter of the best shape evolved
  network.png       work, audits and fraud per epoch; earnings and stakes per miner
  evolution.gif     the best shape's flow field, generation by generation
  startup.gif       the flow starting around the final shape (starting vortex)
  summary.json      headline numbers (used by the dashboard)
"""
import argparse
import glob
import json
import os
import shutil
import sys

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import AutoMinorLocator, MaxNLocator, MultipleLocator

from geometry import shape_outline
from plot_style import BODY, CRIMSON, INK, INK_2, NAVY, RAMP, SIGNED_CMAP, SPEED_CMAP, STEEL, open_frame
from runs import latest_run_dir, write_json
from visualizer import U_IN, Visualizer, draw_speed, load_field, speed_colorbar


# ------------------------------------------------------------------------------ loading
def load_run(run_dir):
    with open(os.path.join(run_dir, "history.json"), encoding="utf-8") as f:
        history = json.load(f)
    net = os.path.join(run_dir, "network")
    events = []
    log = os.path.join(net, "ledger_tx.jsonl")
    if os.path.exists(log):
        with open(log, encoding="utf-8") as f:
            events = [json.loads(line) for line in f if line.strip()]
    participants = {}
    if os.path.exists(os.path.join(net, "participants.json")):
        with open(os.path.join(net, "participants.json"), encoding="utf-8") as f:
            participants = json.load(f)["participants"]
    return history, events, participants


def epoch_stats(events):
    """Tasks, audits and fraud per epoch, reconstructed from the ledger event log."""
    epoch_of, stats = {}, {}
    for e in events:
        if e["ix"] == "create_task":
            epoch_of[e["task"]] = e["epoch"]
            stats.setdefault(e["epoch"], {"tasks": 0, "audits": 0, "fraud": 0})["tasks"] += 1
        elif e["ix"] in ("verify_ok", "slash"):
            s = stats[epoch_of[e["task"]]]
            s["audits"] += 1
            s["fraud"] += e["ix"] == "slash"
    return [stats.get(g, {"tasks": 0, "audits": 0, "fraud": 0}) for g in range(max(stats) + 1)] if stats else []


def miner_stats(events, participants):
    miners = {}
    for e in events:
        if e["ix"] == "register_miner":
            miners[e["signer"]] = {"name": e["name"], "stake": e["stake"], "earned": 0, "tasks": 0,
                                   "caught": 0, "banned": False}
        elif e["ix"] == "submit_result":
            miners[e["signer"]]["tasks"] += 1
        elif e["ix"] == "settle_task":
            miners[e["miner"]]["earned"] += e["paid"]
        elif e["ix"] == "slash":
            m = miners[e["miner"]]
            m["stake"] -= e["penalty"]
            m["caught"] += 1
            m["banned"] = m["banned"] or e["banned"]
    return miners


# ------------------------------------------------------------------------------ figures
def save(fig, out, name):
    path = os.path.join(out, name)
    fig.savefig(path)
    plt.close(fig)
    return path


def integer_axis(axis, major=5):
    axis.set_major_locator(MultipleLocator(major))
    axis.set_minor_locator(MultipleLocator(1))


def fig_convergence(history, out):
    gens = history["generations"]
    fig, ax = plt.subplots(figsize=(7.2, 3.5))
    rng = np.random.default_rng(0)   # a little horizontal jitter so equal designs stay visible
    xs, ys = [], []
    for g in gens:
        pts = [v for v in g["population_ld"] if v > 0]
        xs += [g["gen"]] * len(pts)
        ys += pts
    xs = np.array(xs) + rng.uniform(-0.2, 0.2, len(xs))
    ax.scatter(xs, ys, s=10, facecolors="none", edgecolors=STEEL, linewidths=0.6, zorder=2)
    x = [g["gen"] for g in gens]
    best = [g["best"]["ld"] for g in gens]
    ax.plot(x, best, color=NAVY, linewidth=1.3, marker="o", markersize=2.8, zorder=3)
    gain = 100 * (best[-1] / best[0] - 1) if best[0] > 0 else float("nan")
    k = min(3, len(x) - 1)
    ax.annotate("best design of each generation", (x[k], best[k]), xytext=(-18, 42), textcoords="offset points",
                ha="left", va="bottom", color=NAVY, fontsize=10,
                arrowprops=dict(arrowstyle="-", color=NAVY, linewidth=0.5, shrinkA=1, shrinkB=2))
    ax.annotate(f"$L/D = {best[-1]:.2f}$,  {gain:+.0f}% over generation 0", (x[-1], best[-1]), xytext=(0, 11),
                textcoords="offset points", ha="right", va="bottom", color=NAVY, fontsize=10)
    # Label the cloud on its lowest point, away from the best line
    i = int(np.argmin(ys))
    ax.annotate("every design the miners evaluated", (xs[i], ys[i]), xytext=(14, 4), textcoords="offset points",
                ha="left", va="center", color=INK_2, fontsize=10,
                arrowprops=dict(arrowstyle="-", color=INK_2, linewidth=0.5, shrinkA=0, shrinkB=3))
    ax.set_xlabel("generation")
    ax.set_ylabel("lift-to-drag ratio $L/D$")
    ax.set_xlim(-0.8, x[-1] + 0.8)
    ax.set_ylim(min(0, min(ys)) - 0.1, max(max(ys), best[-1]) * 1.13)
    integer_axis(ax.xaxis)
    ax.yaxis.set_minor_locator(AutoMinorLocator())
    return save(fig, out, "convergence.png")


def pick_generations(gens, k=5):
    """Generation 0, the last one, and evenly spaced generations in between where the best shape changed."""
    changed = [g for i, g in enumerate(gens) if i == 0 or g["best"]["task_id"] != gens[i - 1]["best"]["task_id"]]
    if changed[-1] is not gens[-1] and changed[-1]["best"]["task_id"] != gens[-1]["best"]["task_id"]:
        changed.append(gens[-1])
    if len(changed) <= k:
        return changed
    idx = np.round(np.linspace(0, len(changed) - 1, k)).astype(int)
    return [changed[i] for i in idx]


def fig_shapes(history, out):
    picks = pick_generations(history["generations"])
    colors = RAMP[-len(picks):]
    fig, ax = plt.subplots(figsize=(7.2, 3.2))
    for g, c in zip(picks, colors):
        b = g["best"]
        x, y = shape_outline(b)
        L = b["L"]
        last = g is picks[-1]
        if last:
            ax.fill(x / L, y / L, color=c, alpha=0.10, linewidth=0)
        ax.plot(x / L, y / L, color=c, linewidth=1.5 if last else 0.9,
                label=f"generation {g['gen']:d},  $L/D = {b['ld']:.2f}$")
    ax.annotate("", xy=(0.16, 0.1), xytext=(0.04, 0.1), xycoords="axes fraction",
                arrowprops=dict(arrowstyle="-|>", color=INK, linewidth=0.7, mutation_scale=8))
    ax.text(0.1, 0.13, r"$U_\infty$", transform=ax.transAxes, ha="center", va="bottom", fontsize=11)
    ax.set_aspect("equal")
    ax.set_xlabel("$x/c$")
    ax.set_ylabel("$y/c$")
    ax.xaxis.set_minor_locator(AutoMinorLocator())
    ax.yaxis.set_minor_locator(AutoMinorLocator())
    ax.legend(loc="center left", bbox_to_anchor=(1.03, 0.5), handlelength=1.8, labelspacing=0.6)
    return save(fig, out, "shapes.png")


def fig_before_after(history, run_dir, out):
    gens = history["generations"]
    first, last = gens[0], gens[-1]
    if not (first.get("field") and last.get("field")):
        return None
    fig, axs = plt.subplots(2, 1, figsize=(8.4, 6.2))
    for ax, g, tag in zip(axs, (first, last), ("(a)  best of generation 0", f"(b)  best of generation {last['gen']}")):
        b = g["best"]
        im = draw_speed(ax, *load_field(os.path.join(run_dir, g["field"])), streamlines=True)
        ax.set_title(tag, loc="left", fontsize=10.5)
        ax.set_title(f"$L/D = {b['ld']:.2f}$,   $C_D = {b['cd']:.3f}$,   $C_L = {b['cl']:.3f}$", loc="right",
                     fontsize=10.5)
    speed_colorbar(fig, im, axs, fraction=0.018)
    return save(fig, out, "before_after.png")


def fig_genes(history, out):
    gens = history["generations"]
    x = [g["gen"] for g in gens]
    panels = [(r"angle of attack $\alpha$, deg", [g["best"]["alpha"] for g in gens]),
              (r"camber $h$, cells", [g["best"]["camber"] for g in gens])]
    where = ["nose", "$c/4$", "$c/2$", "$3c/4$", "tail"]
    panels += [(f"thickness $t_{i}$ ({w}), cells", [g["best"]["t_pts"][i] for g in gens]) for i, w in enumerate(where)]
    panels.append((r"mutation step $\sigma$", [g["mutation_scale"] for g in gens]))
    fig, axs = plt.subplots(2, 4, figsize=(10.5, 4.3), sharex=True)
    for ax, (title, y), tag in zip(axs.flat, panels, "abcdefgh"):
        ax.plot(x, y, color=NAVY, linewidth=1.0, drawstyle="steps-post")
        ax.set_title(f"({tag})  {title}", loc="left", fontsize=9.5)
        integer_axis(ax.xaxis, 10)
        ax.yaxis.set_major_locator(MaxNLocator(4))
        ax.yaxis.set_minor_locator(AutoMinorLocator())
        ax.tick_params(labelsize=9)
    for ax in axs[1]:
        ax.set_xlabel("generation")
    fig.tight_layout(w_pad=1.6, h_pad=1.2)
    return save(fig, out, "genes.png")


def fig_network(events, participants, out):
    per_epoch = epoch_stats(events)
    miners = miner_stats(events, participants)
    if not per_epoch:
        return None
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 3.7), gridspec_kw={"width_ratios": [1.65, 1], "wspace": 0.3})

    x = np.arange(len(per_epoch))
    tasks = np.array([s["tasks"] for s in per_epoch])
    audits = np.array([s["audits"] for s in per_epoch])
    a.bar(x, tasks, 0.72, color=STEEL, label="tasks computed by miners")
    a.bar(x, audits, 0.72, color=NAVY, label="of which re-computed by the verifier")
    fraud = [(i, s["fraud"]) for i, s in enumerate(per_epoch) if s["fraud"]]
    top = tasks.max()
    for i, n in fraud:
        a.plot(i, tasks[i] + 0.06 * top, marker="v", color=CRIMSON, markersize=4.5, linestyle="none")
    if fraud:
        i0 = fraud[0][0]
        n_fake = sum(n for _, n in fraud)
        a.annotate(f"fake results caught: {n_fake}", (i0, tasks[i0] + 0.06 * top), xytext=(9, 0),
                   textcoords="offset points", ha="left", va="center", color=CRIMSON, fontsize=9.5)
    a.set_ylim(0, top * 1.18)
    a.set_xlim(-0.8, len(per_epoch) - 0.2)
    a.set_xlabel("epoch (one generation of the search)")
    a.set_ylabel("tasks")
    integer_axis(a.xaxis)
    a.yaxis.set_minor_locator(AutoMinorLocator())
    open_frame(a)
    a.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.0, columnspacing=1.4,
             borderaxespad=0.2)

    names = [m["name"] for m in miners.values()]
    y = np.arange(len(names))
    earned = [m["earned"] for m in miners.values()]
    stake = [m["stake"] for m in miners.values()]
    b.barh(y - 0.18, earned, 0.32, color=NAVY, label="earned")
    b.barh(y + 0.18, stake, 0.32, color=BODY, label="stake left")
    span = max(earned + stake) or 1
    for i, m in enumerate(miners.values()):
        b.text(m["earned"] + 0.015 * span, i - 0.18, f"{m['earned']:g}", va="center", fontsize=8.5, color=INK_2)
        if m["banned"]:
            b.text(m["stake"] + 0.015 * span, i + 0.18, f"{m['stake']:g}   banned after {m['caught']} fakes",
                   va="center", fontsize=8.5, color=CRIMSON)
        else:
            b.text(m["stake"] + 0.015 * span, i + 0.18, f"{m['stake']:g}", va="center", fontsize=8.5, color=INK_2)
    b.set_yticks(y)
    b.set_yticklabels(names)
    b.set_ylim(len(names) - 0.4, -0.75)
    b.set_xlim(0, span * 1.55)
    b.set_xlabel("tokens")
    b.xaxis.set_minor_locator(AutoMinorLocator())
    open_frame(b)
    b.tick_params(axis="y", which="both", left=False)
    b.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.0, borderaxespad=0.2)
    return save(fig, out, "network.png")


# ------------------------------------------------------------------------------ animations
def save_gif(images, path, duration, hold=0, colors=256):
    """Frames at their native size (no resampling, which blurs the type) with one palette for
    the whole animation, built from a sample of frames so it keeps the greys of the text."""
    from PIL import Image
    rgb = [im.convert("RGB") for im in images]
    sample = rgb[::max(1, len(rgb) // 6)][:6] + [rgb[-1]]
    w, h = rgb[0].size
    # Plus a strip of both colour maps and the greys of the text, so rare colours (the colour
    # bar's ends, the type) get palette entries of their own
    t = np.linspace(0, 1, w)
    ramps = [SPEED_CMAP(t)[:, :3], SIGNED_CMAP(t)[:, :3], np.repeat(t[:, None], 3, axis=1)]
    strip = np.concatenate([np.repeat(r[None], h // 3 + 1, axis=0) for r in ramps])[:h]
    sample.append(Image.fromarray((strip * 255).astype(np.uint8)))
    sheet = Image.new("RGB", (w, h * len(sample)))
    for i, im in enumerate(sample):
        sheet.paste(im, (0, h * i))
    palette = sheet.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    frames = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in rgb]
    frames += [frames[-1]] * hold
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration, loop=0, optimize=True)
    return path


def gif_evolution(run_dir, out, duration=500):
    from PIL import Image
    files = sorted(glob.glob(os.path.join(run_dir, "frames", "field_*.png")))
    if not files:
        return None
    images = []
    for f in files:
        with Image.open(f) as im:
            images.append(im.convert("RGB"))
    # Hold the final design for a moment
    return save_gif(images, os.path.join(out, "evolution.gif"), duration, hold=4)


def gif_startup(history, run_dir, out, n_frames=60):
    """The flow starting around the final shape: the starting vortex leaves the trailing edge.

    A dedicated worker run from rest, with vorticity snapshots over the whole evaluation
    window. (The final shapes have steady wakes: the oscillation seen early on decays.)"""
    from PIL import Image
    from worker_runner import run_worker, shape_args

    class _S:  # shape_args() expects attributes
        pass
    b = history["generations"][-1]["best"]
    s = _S()
    s.L, s.t_pts, s.alpha, s.camber = b["L"], b["t_pts"], b["alpha"], b["camber"]
    steps = history["config"].get("steps", 6000)
    every = max(1, steps // n_frames)
    tmp = os.path.join(run_dir, "report", "startup_tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    res = run_worker(shape_args(s), run_dir=tmp, threads=None, timeout=None,
                     extra_args=["--steps", str(steps), "--avg", str(steps),
                                 "--snap-every", str(every), "--snap-prefix", "w"])
    if res.get("status") != "ok":
        return None
    nx, ny = res["nx"], res["ny"]
    snaps = [np.fromfile(f, dtype=np.float32).reshape(ny, nx)[:, 60:]
             for f in sorted(glob.glob(os.path.join(tmp, "w_*.bin")))]
    stack = np.stack(snaps)
    # Colour scale from the developed flow; the first instants are far stronger and saturate
    lim = float(np.percentile(np.abs(stack[len(snaps) // 2:]), 99.5)) or 1e-6
    # The body is zero in every snapshot; an isolated exact zero in the flow is not
    solid = np.all(stack == 0, axis=0)
    solid[[0, 1, -2, -1], :] = False
    solid[:, -1] = False
    frames = []
    for k, w in enumerate(snaps):
        fig, ax = plt.subplots(figsize=(9, 3.4), dpi=150)
        ax.imshow(np.ma.masked_where(solid, w), cmap=SIGNED_CMAP.with_extremes(bad=BODY),
                  vmin=-lim, vmax=lim, origin="upper", interpolation="bilinear")
        ax.contour(solid, levels=[0.5], colors=INK, linewidths=0.6)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.tick_params(which="both", top=False, right=False)
        ax.set_title(r"vorticity $\omega_z$ as the flow starts around the final shape", loc="left",
                     fontsize=11.5, style="italic")
        chords = (k * every + 1) * U_IN / b["L"]
        ax.set_title(rf"$tU_\infty/c = {chords:.1f}$", loc="right", fontsize=11.5)
        fig.tight_layout()
        fig.canvas.draw()
        frames.append(Image.fromarray(np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()))
        plt.close(fig)
    shutil.rmtree(tmp, ignore_errors=True)
    # Rest on the developed flow
    return save_gif(frames, os.path.join(out, "startup.gif"), 80, hold=10)


# ------------------------------------------------------------------------------ summary
def summary(history, events, participants):
    gens = history["generations"]
    best = gens[-1]["best"]
    first_ld = gens[0]["best"]["ld"]
    first_reach = next(g["gen"] for g in gens if g["best"]["task_id"] == best["task_id"])
    per_epoch = epoch_stats(events)
    miners = miner_stats(events, participants)
    slashes = [e for e in events if e["ix"] == "slash"]
    refunds = [e["refund"] for e in events if e["ix"] == "close_job"]
    budget = next((e["budget"] for e in events if e["ix"] == "create_job"), None)
    v = history.get("verification")
    return {
        "run": history["run"],
        "finished": history.get("finished", False),
        "elapsed_s": history.get("elapsed", gens[-1].get("elapsed")),
        "generations": len(gens),
        "best": {**best, "found_in_generation": first_reach},
        "first_ld": first_ld,
        "improvement_pct": 100 * (best["ld"] / first_ld - 1) if first_ld > 0 else None,
        "verification": None if not v else {
            "short_ld": v["short_ld"], "long_ld": v["ld"], "steps": v["steps"],
            "diff_pct": 100 * (v["ld"] / v["short_ld"] - 1) if v["short_ld"] else None},
        "network": {
            "tasks": sum(s["tasks"] for s in per_epoch),
            "audits": sum(s["audits"] for s in per_epoch),
            "fraud_caught": len(slashes),
            "slashed": sum(e["penalty"] for e in slashes),
            "to_verifier": sum(e["to_verifier"] for e in slashes),
            "budget": budget,
            "paid_to_miners": sum(m["earned"] for m in miners.values()),
            "refunded": refunds[0] if refunds else None,
            "banned": [m["name"] for m in miners.values() if m["banned"]],
        },
    }


def rerender_frames(history, run_dir):
    """Draw the per-generation frames again from the saved flow fields (after a style change)."""
    vis = Visualizer(os.path.join(run_dir, "frames"))
    for g in history["generations"]:
        field = g.get("field") and os.path.join(run_dir, g["field"])
        if field and os.path.exists(field):
            vis.render_field(g["gen"], g["best"]["ld"], field)


def build_report(run_dir, animate=True, frames=False):
    history, events, participants = load_run(run_dir)
    if not history["generations"]:
        print("No generations yet.")
        return None
    out = os.path.join(run_dir, "report")
    os.makedirs(out, exist_ok=True)
    if frames:
        rerender_frames(history, run_dir)
    made = [fig_convergence(history, out), fig_shapes(history, out), fig_before_after(history, run_dir, out),
            fig_genes(history, out), fig_network(events, participants, out), gif_evolution(run_dir, out)]
    if animate:
        made.append(gif_startup(history, run_dir, out))
    write_json(os.path.join(out, "summary.json"), summary(history, events, participants))
    for p in made:
        if p:
            print(f"  {os.path.relpath(p, run_dir)}")
    print(f"Report: {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="Build the static report for a DeCFD run")
    ap.add_argument("run_dir", nargs="?", help="run folder (default: the latest run)")
    ap.add_argument("--no-anim", action="store_true", help="skip the start-up animation")
    ap.add_argument("--frames", action="store_true",
                    help="also redraw the per-generation frames from the saved flow fields")
    args = ap.parse_args()
    run_dir = args.run_dir or latest_run_dir()
    if not run_dir or not os.path.exists(os.path.join(run_dir, "history.json")):
        sys.exit("No run folder found. Run app.py first, or pass a run folder.")
    build_report(run_dir, animate=not args.no_anim, frames=args.frames)


if __name__ == "__main__":
    main()
