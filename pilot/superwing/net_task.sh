#!/usr/bin/env bash
# One SuperWing condition as a DeCFD network task, computed in the pilot image.
#
#   net_task.sh <input.json> <work dir> <condition> <MPI processes> <ADflow options as base64 JSON> [restart sha256]
#
# The work dir keeps the mesh between tasks of the same case and is rebuilt only when the
# case's input.json changes. A finished solve's volume solution goes into the store
# ($STORE, content-addressed: <sha256>.cgns), where a verifier can restart from it.
# With a restart sha256 the run starts from that stored solution instead (a restart audit;
# the options then carry restartFile=/store/<sha256>.cgns).
#
# Prints one JSON line: CL, CD, CMz, cycles, wall time, the sha256 of output.json and of the
# volume solution, and the first and last fine-grid cycles (density residual, CL, CD);
# or {"status": "error", ...}.
set -uo pipefail
INPUT="$1"; WORK="$2"; IC="$3"; NP="$4"
OPTS="$(printf '%s' "$5" | base64 -d)"
RESTART="${6:-}"
IMAGE="${IMAGE:-decfd-superwing}"
STORE="${STORE:-/srv/decfd/store}"

case "$WORK" in
  /srv/decfd/*) ;;
  *) echo '{"status": "error", "code": "work dir must be under /srv/decfd"}'; exit 2 ;;
esac
mkdir -p "$WORK" "$STORE"
chmod 777 "$STORE"                  # miner nodes on the Windows side write manifests here
if [ -n "$RESTART" ]; then
  if [ ! -f "$STORE/$RESTART.cgns" ]; then
    echo '{"status": "error", "code": "the solution to restart from is not in the store"}'; exit 0
  fi
  if [ "$(sha256sum "$STORE/$RESTART.cgns" | cut -d' ' -f1)" != "$RESTART" ]; then
    echo '{"status": "error", "code": "the stored solution does not match its hash"}'; exit 0
  fi
fi
if ! cmp -s "$INPUT" "$WORK/input.orig.json" || [ ! -f "$WORK/wing_vol.cgns" ]; then
  rm -rf "${WORK:?}"/*              # a different case: start from an empty directory
  cp "$INPUT" "$WORK/input.json"
  cp "$INPUT" "$WORK/input.orig.json"
fi
# One solve at a time per machine: two 3.5M-cell solves at once overflow a 16 GB laptop
exec 9>/srv/decfd/.solve.lock
flock 9
touch "$WORK/.task_start"
chown -R 1000:1000 "$WORK"           # the image runs as mdolabuser (uid 1000)
docker run --rm -v "$WORK":/sim/cases/case -v "$STORE":/store:ro "$IMAGE" --np "$NP" --conditions "$IC" \
  --adflow-options "$OPTS" >> "$WORK/run.log" 2>&1

VOL="$WORK/$IC/wing_000_vol.cgns"
VOL_SHA=""
if [ -f "$VOL" ] && [ "$VOL" -nt "$WORK/.task_start" ]; then
  VOL_SHA="$(sha256sum "$VOL" | cut -d' ' -f1)"
  if [ -z "$RESTART" ]; then         # publish a computed solution; a restart audit publishes nothing
    ln -f "$VOL" "$STORE/$VOL_SHA.cgns" 2>/dev/null || cp "$VOL" "$STORE/$VOL_SHA.cgns"
  fi
fi

python3 - "$WORK" "$IC" "$VOL_SHA" <<'PY'
import hashlib, json, os, re, sys
work, ic, vol_sha = sys.argv[1], int(sys.argv[2]), sys.argv[3]
out = {"status": "error", "code": "no result"}
fine = re.compile(r"^\s+1\s+\d+\s+\d+\s+(DADI|ANK|NK|RK)\s")
try:
    out_path = os.path.join(work, str(ic), "output.json")
    fresh = os.path.exists(out_path) and os.path.getmtime(out_path) >= os.path.getmtime(os.path.join(work, ".task_start"))
    with open(os.path.join(work, "result.json")) as f:
        cond = {c["ic"]: c for c in json.load(f).get("conditions", [])}.get(ic)
    if fresh and cond and "CL" in cond:
        with open(out_path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(work, "input.json")) as f:
            area = json.load(f).get("surface_area")
        cycles = []
        with open(os.path.join(work, str(ic), "adflow.log"), errors="replace") as f:
            for line in f:
                if fine.match(line):
                    p = line.split()
                    cycles.append({"ResRho": float(p[7]), "CL": float(p[9]), "CD": float(p[10])})
        out = {"status": "ok", "state": cond["state"], "CL": cond["CL"], "CD": cond["CD"], "CMz": cond["CMz"],
               "n_step": cond["n_step"], "seconds": cond["seconds"], "output_sha256": digest, "surface_area": area,
               "first": cycles[0] if cycles else None, "last": cycles[-1] if cycles else None}
        if vol_sha:
            out["vol_sha256"] = vol_sha
    elif cond:
        out = {"status": "error", "code": cond.get("state")}
except Exception as e:   # report, never crash: the node decides what to do
    out = {"status": "error", "code": str(e)[:200]}
print(json.dumps(out))
PY
