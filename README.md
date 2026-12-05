# DeCFD

![Vorticity as the flow starts around a wing profile designed on the network](docs/demo/data/run/report/startup.gif)

**A Solana compute network for engineering simulation.** Miners run CFD on their own
machines. Clients pay in USDC. A verifier audits a sample of the work, and a miner caught
faking a result loses its stake. Cheating costs more than it earns.

![Lift and drag of a TU Munich SuperWing wing at all eight published flight conditions: DeCFD on one laptop against the 160-core cluster](docs/superwing/agreement.png)

**Industrial RANS, recomputed on one laptop.** We took a 3D transonic wing from TU Munich's
SuperWing dataset and ran all eight of its published flight conditions with the authors' own
pipeline: a 3.5-million-cell mesh and the ADflow RANS solver. A 16 GB laptop reproduced the
results of their 160-core cluster to 0.00013 in lift and 0.3 counts in drag.
**[Interactive comparison →](https://chuikomykhail-droid.github.io/DeCFD/superwing/)**

- **8 of 8** flight conditions match the cluster within the tolerance we set before the runs.
- **3 minutes** to catch a miner that stopped its solve early. Recomputing the task would take
  1.5 hours; instead, the verifier restarts the solver from the miner's own flow field.
- **571 tasks and 1,863 transactions** on Solana devnet in one run, with four office laptops as
  miners. One miner faked results: all three fakes were caught and it was banned.
- **Paid in USDC.** Escrow, stakes, rewards and slashing are SPL token transfers, live on devnet
  since 4 December 2026.

[SuperWing comparison](https://chuikomykhail-droid.github.io/DeCFD/superwing/) ·
[Demo dashboard](https://chuikomykhail-droid.github.io/DeCFD/demo/) ·
[Program on devnet](https://explorer.solana.com/address/5ChZDUU3RrNuUBHUBfNgFhj44bNoq5VRQ7cTXwrLrQPC?cluster=devnet)

## The problem

Engineering design runs on simulation: hundreds of CFD cases per design, thousands per
optimization. They are independent of each other, which makes them a natural workload for a
compute network. The hard part is trust. A result computed by a stranger is a few numbers,
and checking them honestly means running the case again.

DeCFD makes a fake result a losing bet. Every miner stakes money, every result is committed
by hash before anyone checks it, and a hidden random sample is audited. A caught miner loses
half its stake, and half of that goes to the verifier who caught it. The client's budget sits
in escrow and pays only for work that survives the audits.

## How a result is checked

Two workloads need two kinds of audit:

| | 2D lattice Boltzmann (our solver) | 3D RANS (ADflow, MPI) |
|---|---|---|
| Does a rerun give the same bits? | yes, on any x86 CPU: the job pins the binary's hash | no: MPI adds numbers in a different order |
| What the verifier does | recomputes a random 20%, plus every result the optimizer is about to build on | restarts the solver from the miner's committed flow field for 30 cycles |
| A result passes if | the hash is identical | the field starts converged (residual below 2) and stays at the claimed lift ±0.001 and drag ±1 count |
| Cost of one check | one more solve, seconds | minutes, against 1.5 hours for a recompute |

Each job runs through the same Solana program:

1. The client opens a **job** and escrows its budget. The job pins the solver: the hash of
   `worker.exe`, or of the container recipe for RANS.
2. Each case becomes a **task** that reserves one reward and pins the hash of its inputs.
3. Miners compute and **commit** a hash of their result. A RANS miner also stores its 200 MB flow
   field by hash.
4. The verifier **audits** a sample chosen by a secret seed. The seed's hash is published before
   the tasks and the seed after them, so miners cannot predict the sample and anyone can check it.
5. A failed audit **slashes** the miner. Every surviving task is **settled** (paid), and the
   unspent budget returns to the client.

All chain access goes through one interface, [`network/ledger.py`](orchestrator_py/network/ledger.py),
with two implementations: the Anchor program in [`solana/programs/decfd`](solana/programs/decfd/src/lib.rs)
and an in-memory mock of the same rules for tests. Design, protocol and economics:
[architecture.md](architecture.md).

## SuperWing: real RANS on the network

[SuperWing](https://huggingface.co/datasets/yunplus/SuperWing) is a public dataset of 3D
transonic wings from the Thuerey group at TU Munich. We recomputed shape 0 with the group's own
pipeline ([AeroTransformer](https://github.com/tum-pbs/AeroTransformer)): a pyHyp mesh and an
ADflow RANS solve in the MDO Lab Docker image.

| | |
|---|---|
| Conditions within tolerance | 8 of 8 (Mach 0.75–0.77, angle of attack 2.3–9.4°) |
| Largest lift difference | 0.00013 (tolerance 0.001) |
| Largest drag difference | 0.30 counts (tolerance 1 count) |
| Cost | 17 hours on a Ryzen 5 6600H laptop, 5.9 GB peak memory |

![Pressure coefficient on the upper surface of the SuperWing wing and along the chord at three spanwise stations, from our ADflow solve](docs/superwing/wing_cp.png)

*Our solve at condition 7 (Mach 0.76, 9.4°): pressure on the upper surface, and along the
chord at three stations, with a weak shock near the root. Drawn from ADflow's own surface output
by [pilot/superwing/wing_cp.py](pilot/superwing/wing_cp.py).*

Two things had to be found first ([pilot/README.md](pilot/README.md)):

- **Geometry.** The dataset's `configs.dat` gives the root geometry only approximately. A root
  adjustment fitted to the published surface reproduces it to 5×10⁻⁸.
- **Normalisation.** The cluster divided forces by a planform area 3.49% larger than the
  published geometry's. All three coefficients carried the same factor; the forces agree. The
  comparison uses the cluster's area. A second wing confirms it: the areas predict a factor of
  1.0318 for it, and its lift and moment came out 1.0318 times the cluster's.

**As network tasks.** A SuperWing job pins the container recipe (the base image by digest, the
TU Munich scripts, our runner), the way an LBM job pins `worker.exe`. Each task carries the
wing, the flight condition, the solver settings and a hash over the case file. The deployed
program needed no change for RANS.

**Restart audits.** A miner commits to its converged flow field and stores it by hash, with a
manifest of its result. The verifier checks the manifest against the on-chain commitment and
the file against the manifest. Then it restarts ADflow from that field on its own mesh for 30
cycles. A real solution starts converged, with the claimed lift and drag, and stays there. A
run stopped early starts with a residual ten times too high. A made-up result has no field
behind it at all.

![Density residual of each miner's flow field when the verifier restarts the solver from it](docs/superwing/restart_audit.png)

**The live job** ([network on devnet](https://explorer.solana.com/address/EYhdsuQu8uDBkjgm86vG1h1HyVdDhbfAXngTTJJcU655?cluster=devnet)):
four conditions of shape 0 and three miner nodes on one laptop, each with its own wallet. One
node was honest. One submitted made-up numbers. One stopped at 300 of the 1,500 cycles and
claimed the full run. The verifier checked one task of each, picked by a committed seed:

| Task | Miner | Audit | Result |
|---|---|---|---|
| condition 7 | honest | restart: residual 1.4, lift moved 1e-5 in 30 cycles | verified, paid |
| condition 3 | made-up numbers | no flow field behind the commitment | [slashed](https://explorer.solana.com/tx/5jbtkcYW12xxtqZzQbFoxAboHaBuWtpAAVB2Qt4rBGh6fxQ2qXNgjkGGuGws44ywuam9y1FLcoU2ei4bSmuguNRM?cluster=devnet) half its stake |
| condition 5 | stopped early | restart: residual 20.9, over the limit of 2 (2.9 min) | [slashed](https://explorer.solana.com/tx/EJgwktDBMpuD1ZkSHhCq3SSabnRzsR5z3NKcPg9AMsENnJwhRgq8XmWGjBua353FcyJjx8z6EL5fB9aHzWk2fLp?cluster=devnet) half its stake |
| condition 1 | honest | not sampled | paid after the challenge window |

The honest node's two results agree with the TU Munich cluster within the tolerance (lift
1e-5 and 3e-4, drag 0.4 and 0.2 counts). It earned 200 tokens; the client got the other 200 back.

```powershell
docker build -t decfd-superwing pilot/superwing           # in WSL/Linux, once
python orchestrator_py/superwing_job.py --case pilot/superwing/cases/shape0000 --conditions 1,3,5 `
    --ledger devnet --remote 2                             # client and verifier
python orchestrator_py/miner_node.py --name a --superwing  # each miner node
```

`--ledger mock --local 2 --lazy 1` runs the same job in one process, with no chain, one honest
miner and one that fakes its results. `--audit full` recomputes audited tasks instead of
restarting them; `miner_node.py --cheat-prob 1` and `--cheat-cycles 300` make a node cheat.

## The network at scale: four laptops on devnet

```
python orchestrator_py/app.py --ledger devnet --remote 4 --miners 2 --cheaters 1 --pop 20 --gen 30 --quiet-net
```

A genetic algorithm searched for a 2D wing profile while the network computed its candidates.
Four 2019 office laptops (Dell Latitude 5400, Core i5-8365U) ran the packaged miner node, each
with its own devnet wallet. They never talked to the coordinator: they read their tasks from
the program and submitted signed results to it. The coordinator added one honest miner and one
that fakes results. Seed 42, 47 minutes.

| | |
|---|---|
| Tasks / audits | 571 / 144 (25% recomputed) |
| Laptops | 452 tasks (113 each), every result signed by the laptop's own wallet |
| Fraud | 3 fakes, all caught; the cheater was banned in generation 0 |
| Job budget 6000 | 5680 paid for honest work, 320 refunded to the client |
| Slashed stake 87.5 | 43.75 to the verifier, 43.75 to the treasury |
| On chain | 1,863 transactions; their base fees came to 0.0093 SOL |
| Best lift / drag | 1.08 in generation 0 → **2.39** in generation 29 (+122%) |

![Tasks and audits per epoch; earnings and stakes per miner](docs/demo/data/run/report/network.png)

The [demo dashboard](https://chuikomykhail-droid.github.io/DeCFD/demo/) replays the whole run:
the evolution, the miners and their stakes, a timeline of every task, and every transaction
linked to the Solana explorer.

## Paid in USDC

The program moves money as SPL token transfers: the client's budget into a job escrow, each
miner's stake into its own vault, rewards out to miners, slashed stake to the verifier and a
treasury. On mainnet the token is USDC. On devnet it is a test token with USDC's 6 decimals.

The first run with the token (4 December 2026, 16 tasks, a lazy miner faking every result it
got) matched the run's report to the unit. 140 tokens went to miners, 40 were refunded, and both
fakes were caught: the lazy miner's stake went 400 → 200 → 100, with the 300 split between the
verifier and the treasury. Then the escrow account closed. Transactions:
[a slash](https://explorer.solana.com/tx/SCLu3jQqTfymvASfANfVY1vaE736a2cev8QA275ohxMq3PzzcYzkz7FRyfGF8EMoAmHrW6DZ3HJB1V4UresXMeZ?cluster=devnet),
[a payout](https://explorer.solana.com/tx/4y7cmh3jpjjv55QeFnJeqDWwcwVDUio5kNpesp2MaGEMeUispzb13S9vMotxaBPsBeLuMapf1p1XDMLguEijrzNK?cluster=devnet),
[the refund](https://explorer.solana.com/tx/2VD6TAnPuCV41Qrc2crJ9s8N8nBGntPc33fCFA3wqVHSHCEJ43SRU19zTKQJUay4LzwthsSe1C1uBtk2ZRryfLnK?cluster=devnet).
Accounts and the build: [solana/README.md](solana/README.md).

## The teaching-scale workload: 2D shapes by lattice Boltzmann

Our own solver is a 2D lattice-Boltzmann wind tunnel (D2Q9) in C++. It is fast, small and
bit-exact on every x86 CPU, so the network can audit it by plain recomputation. A genetic
algorithm uses it to evolve wing profiles. In the demo run, the random shapes of generation 0
reach a lift-to-drag ratio of at most 1.08. The final shape, a cambered profile at 14.6°,
reaches 2.39, and a 30,000-step rerun of it gives 2.40.

![The best shape of each generation and the flow around it, over 30 generations](docs/demo/data/run/report/evolution.gif)

The solver is checked against the textbook benchmark, flow past a circular cylinder. At 40
cells per diameter, drag, wake length, shedding frequency and lift amplitude at Re = 20, 40 and
100 fall inside the published ranges. The one exception is the Re = 20 wake length, 1.4% above
its range. [Full report](docs/validation/cylinder.md).

![Vortex street behind a cylinder at Re = 100](docs/validation/vortex_street.png)

## Quick start (Windows)

Requirements: Python 3.9+ and Visual Studio 2019+ (or Build Tools) with the
*Desktop development with C++* workload.

```powershell
pip install -r orchestrator_py/requirements.txt
powershell -ExecutionPolicy Bypass -File build.ps1          # -> worker_cpp\worker.exe
python orchestrator_py/serve.py                             # dashboard at http://localhost:8000
python orchestrator_py/app.py --pop 12 --gen 20 --quiet-net # ≈ 12 min on a 12-thread laptop
```

Open the dashboard while the run is going: it updates every two seconds, and the *Network
activity* timeline shows which miner is computing which task. The report (`report/` in the run
folder) is built at the end. All options of `app.py` are listed in
[architecture.md](architecture.md#9-options-of-apppy).

**On Solana devnet, with remote miners.** The program is already deployed;
[solana/README.md](solana/README.md) shows how to build and deploy your own copy with the Agave
CLI. With a funded client wallet in `.keys/client.json`:

```powershell
python orchestrator_py/devnet.py mint                      # once: the devnet test token
python orchestrator_py/devnet.py status                    # program, token, wallets, balances
python orchestrator_py/package_miner.py --machines 4       # zip with miner.exe + funded node wallets
# copy decfd-miner.zip to each machine, run start.bat there (it waits for a run), then:
python orchestrator_py/app.py --ledger devnet --remote 4 --pop 12 --gen 10 --quiet-net
```

Each node first recomputes reference cases and refuses to join if its CPU does not reproduce
them bit for bit. It then registers with a stake, finds its tasks on chain and signs its own
results.

| Command | What it does |
|---|---|
| `python orchestrator_py/app.py` | Smoke test: 4 shapes × 3 generations, about a minute |
| `python orchestrator_py/report.py [run]` | Rebuild a run's report (`--frames` also redraws the flow frames) |
| `python orchestrator_py/export_demo.py [run]` | Export the dashboard and a run to `docs/demo/` (GitHub Pages) |
| `python pilot/superwing/figures.py` | Redraw the SuperWing figures from `docs/superwing/data.json` |
| `python pilot/superwing/wing_cp.py <condition>/wing_000_surf.plt 7` | Draw the surface pressure of one condition from ADflow's surface file |
| `python -m unittest discover -s tests` | Ledger rules, worker determinism, fraud detection (≈ 15 s) |
| `python validation/cylinder.py` | Cylinder benchmark (≈ 1.5 h; needs the bigger-grid builds, see the script) |

**CMake** (any platform; tested with MSVC, GCC/Clang with OpenMP should work):

```bash
cmake -S worker_cpp -B worker_cpp/build/cmake -DCMAKE_BUILD_TYPE=Release
cmake --build worker_cpp/build/cmake --config Release      # -> worker_cpp/worker[.exe]
```

## Status and the road to mainnet

| Layer | State |
|---|---|
| Solana program (Anchor 1.2): escrow, tasks, stakes, commitments, audits, slashing, payouts in USDC | on devnet: [`5ChZDUU3…7cTXwrLrQPC`](https://explorer.solana.com/address/5ChZDUU3RrNuUBHUBfNgFhj44bNoq5VRQ7cTXwrLrQPC?cluster=devnet) |
| RANS tasks: SuperWing wings, ADflow in a pinned container, restart audits | live job on devnet |
| Remote miner node: finds its tasks on chain, signs its own results | packaged for Windows machines without Python |
| Lattice-Boltzmann worker, validated on the cylinder benchmark; genetic algorithm | done |
| Dashboard (live and replay), run report, mock ledger, tests | done |

Before mainnet:

- **More than one verifier.** Today a single trusted verifier audits everything. It needs a
  verifier set, a fee per audit, and an audit seed drawn on chain rather than committed off chain.
- **Storage for flow fields.** A RANS miner stores a 200 MB volume solution per task, by hash.
  In the pilot all nodes share one local content-addressed store; a network needs storage that
  every verifier can reach and that outlives the challenge window.
- **Unstake.** There is no instruction to withdraw a stake yet. It needs a delay longer than
  the challenge window, so a miner cannot pull its stake before its last tasks are audited.
- **Rent.** Task accounts are not closed after payment, so their rent is not reclaimed yet.

## Honest caveats

- **2D physics.** The lattice-Boltzmann workload is 2D and laminar at a Reynolds number of
  about 180: the regime of insects and micro-drones, not of aircraft. Its shapes are optimal for
  this model, not real wings. The RANS workload is the one engineers would recognise.
- **RANS cost.** A SuperWing condition takes about 1.5–2 hours on a 6-core laptop and about
  6 GB. The authors' approximate Newton-Krylov solver needs more than 16 GB, so we ran the
  multigrid smoother, which needs more cycles to reach the same answer. Case files travel with the
  repository and the image is built from the pinned recipe; a production network would fetch
  both by content hash.
- **Devnet only.** The program pays in a test token with USDC's decimals, and the verifier is
  trusted. Bit-exact audits need every miner to run the same binary; the job pins its hash, and
  nodes check their CPU with a self-test before they join.

## Repository layout

```
worker_cpp/main.cpp          LBM solver: shape parameters in, drag/lift JSON out; build.ps1 builds it
orchestrator_py/app.py       genetic algorithm (the network's client)
orchestrator_py/network/     Ledger interface, devnet client, mock program, wallets, miners, ComputeNetwork
orchestrator_py/miner_node.py      remote miner node; package_miner.py builds it for Windows
orchestrator_py/superwing_job.py, superwing_tasks.py   SuperWing (RANS) jobs: tasks, tolerance and restart audits
orchestrator_py/devnet.py    devnet setup, status, token and funding
orchestrator_py/report.py    run report; plot_style.py is the one style of every figure
pilot/superwing/             SuperWing pilot: TU Munich scripts, container, case builder, comparison, figures
solana/                      Anchor program (programs/decfd), IDL, deployment notes
dashboard/                   web dashboard (HTML/JS, no build step); serve.py, export_demo.py
validation/cylinder.py       solver validation
tests/                       unit and end-to-end tests
docs/                        GitHub Pages: SuperWing comparison, demo dashboard, validation report;
                             fonts/ holds Latin Modern (GUST Font License) for the figures and pages
architecture.md              design, protocol, economics, options, validation, limitations
```

## Built during Dev3pack (27–29 November 2026)

The network, the Solana program, the four-laptop devnet run and the dashboard existed before the
hackathon. During it we built:

- the SuperWing pilot: the case builder, the container, the runner, the comparison, and the
  runs. We had studied the dataset the week before; the pilot code was committed from the night
  of 26–27 November;
- SuperWing tasks on the network: the pipeline and task hashes, tolerance audits, restart audits
  from the miner's committed flow field, the miner node's container mode, `superwing_job.py`;
- the live devnet job with an honest node and two cheating ones;
- a devnet fix for jobs that run for hours (a landed transaction was taken for dropped);
- the [comparison page](https://chuikomykhail-droid.github.io/DeCFD/superwing/).

USDC payments and the port to Anchor 1.2 came after the hackathon, in December 2026.

## License

[MIT](LICENSE). The Latin Modern fonts in `docs/fonts` are under the
[GUST Font License](docs/fonts/GUST-FONT-LICENSE.TXT).
