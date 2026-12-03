# DeCFD on-chain program

`programs/decfd/src/lib.rs` is an Anchor program implementing the ledger specified in
[`orchestrator_py/network/ledger.py`](../orchestrator_py/network/ledger.py): network config,
miner stakes, job escrow, simulation tasks, audits with slashing, payouts, cancellation.
The Python client is [`orchestrator_py/network/solana_ledger.py`](../orchestrator_py/network/solana_ledger.py);
[`idl/decfd.json`](idl/decfd.json) is the program's interface, generated from `lib.rs`.

Money is an SPL token, fixed per network by `initialize`: USDC on mainnet, and on devnet a
test token with USDC's 6 decimals (`devnet.py mint` creates it). Stakes, budgets, rewards,
slashes and refunds all move in that token; SOL only pays rent and transaction fees. The
program keeps the tokens in token accounts it owns through PDAs, so no one holds a key to them.
In the orchestrator 1 token = 0.01 USDC (10,000 base units): a 100-token reward is 1 USDC.

First run with the devnet test token (4 December 2026, `app.py --ledger devnet --pop 6 --gen 3
--cheaters 1 --cheat-prob 1 --verify-rate 0.5`): 16 tasks, 11 audits, both fakes of the lazy
miner caught. The token accounts on chain matched the run's report to the unit: 140 tokens paid
to miners, 40 refunded, the lazy miner's stake slashed 400 → 200 → 100 with the 300 split between
the verifier and the treasury, the escrow account closed. Transactions: [a slash](https://explorer.solana.com/tx/SCLu3jQqTfymvASfANfVY1vaE736a2cev8QA275ohxMq3PzzcYzkz7FRyfGF8EMoAmHrW6DZ3HJB1V4UresXMeZ?cluster=devnet),
[a payout](https://explorer.solana.com/tx/4y7cmh3jpjjv55QeFnJeqDWwcwVDUio5kNpesp2MaGEMeUispzb13S9vMotxaBPsBeLuMapf1p1XDMLguEijrzNK?cluster=devnet),
[the refund](https://explorer.solana.com/tx/2VD6TAnPuCV41Qrc2crJ9s8N8nBGntPc33fCFA3wqVHSHCEJ43SRU19zTKQJUay4LzwthsSe1C1uBtk2ZRryfLnK?cluster=devnet).

| Account | Seeds | Holds |
|---|---|---|
| Config | `"config", admin, network_id` | token mint, verifier, min stake, slash rate, verifier share, challenge window, treasury total |
| Miner | `"miner", config, authority` | stake, earnings, tasks, catches, status |
| Job | `"job", config, job_id` | budget, reward, pinned worker hash, solver settings |
| Task | `"task", job, index` | shape parameters, assigned miner, result (fx, fy, cd, cl), result hash, status |
| Treasury vault | `"treasury", config` | token account: the slashed stake that does not go to the verifier (authority: Config) |
| Stake vault | `"stake", miner` | token account: the miner's locked stake (authority: Miner) |
| Escrow vault | `"escrow", job` | token account: the job's budget (authority: Job); closed by `close_job` |

Rewards go to the miner's associated token account, the verifier's share of a slash to the
verifier's, refunds to the client's. The client creates a miner's account in the same
transaction as `settle_task` if it does not exist yet.

| Instruction | Signer | Effect |
|---|---|---|
| `initialize` | admin | create a network instance and its treasury for one token mint |
| `register_miner` | miner | move the stake from the miner's token account into its stake vault |
| `create_job` | client | move the budget from the client's token account into the job's escrow |
| `create_task` | client | reserve one reward; record the shape and who should compute it |
| `submit_result` | assigned miner | publish the result and commit to its hash |
| `resolve_challenge` | verifier | match: verified; mismatch: slash (part to the verifier), release the reward, ban below min stake |
| `settle_task` | anyone | pay a verified task, or a submitted one whose challenge window has passed |
| `cancel_task` | client | withdraw an open task nobody computed |
| `close_job` | client | refund the unreserved escrow and close the escrow account |

## Building and deploying

The program is built with Anchor 1.2 for SBPF v3. Since epoch 1224 (December 2026) devnet
rejects deployments of SBPF v0, v1 and v2 programs (SIMD-0500). Anchor 0.30 with the Solana
1.18 tools builds v0, and so did Solana Playground when this program was first deployed from it;
programs deployed earlier keep running. The toolchain is the Agave CLI (4.4.2 here), on Linux or
in WSL:

```
sh -c "$(curl -sSfL https://release.anza.xyz/v4.4.2/install)"     # plus Rust (rustup) and build-essential
cd solana/programs/decfd
cargo-build-sbf --arch v3                                           # -> target/deploy/decfd.so
solana program deploy target/deploy/decfd.so --program-id <PROGRAM_ID>     --upgrade-authority <AUTHORITY.json> -k <FEE_PAYER.json> -u devnet
```

For a new copy, deploy without `--program-id` (the CLI makes one), put the id into
`declare_id!` and rebuild. If the public RPC drops writes ("Max retries exceeded"), write the
code into a buffer with your own keypair, which a second run resumes, then deploy from it:
`solana program write-buffer decfd.so --buffer buf.json ...` and
`solana program deploy --buffer buf.json --program-id <PROGRAM_ID> ...`. A failed deploy
leaves its buffer holding the rent (~1.2 SOL); `solana program close <BUFFER>` returns it.

Then, locally: `python orchestrator_py/devnet.py setup <PROGRAM_ID>`, fund the client wallet it
prints with ~1 SOL (https://faucet.solana.com), `python orchestrator_py/devnet.py mint` (the test
token) and `python orchestrator_py/app.py --ledger devnet --pop 8 --gen 8`.

The IDL without the Anchor CLI (any OS with Rust):

```
cd solana/programs/decfd
set ANCHOR_IDL_BUILD_PROGRAM_PATH=%CD%
set ANCHOR_IDL_BUILD_RESOLUTION=TRUE
set ANCHOR_IDL_BUILD_SKIP_LINT=TRUE
cargo test __anchor_private_print_idl --features idl-build -- --show-output --quiet > idl.out
```

`idl.out` holds the program, address and error sections that `anchor build` merges into
`idl/decfd.json` (with the `decfd::` prefixes of type names dropped). The IDL is the same as
under Anchor 0.30, so the client did not change with the upgrade.
[`tests/test_solana_usdc.py`](../tests/test_solana_usdc.py) runs a whole job through the Python
client and checks every instruction it sends against that file: accounts, order, signer and
writable flags, PDAs and account layouts.

## Remote miners

`orchestrator_py/miner_node.py` runs a miner on any computer with the same `worker.exe`: it finds the
tasks assigned to it on chain (a `getProgramAccounts` filter on the task's assignee and status),
checks the job's pinned worker hash and the task's parameter hash, computes, and submits.

```
python orchestrator_py/app.py --ledger devnet --remote-miners <NODE_ADDRESS>   # prints the network address
python orchestrator_py/miner_node.py --config <NETWORK_ADDRESS> --name alice   # on the miner's machine
```

## Checking the encoding without a validator

The Python client encodes instructions and decodes accounts by hand (Anchor discriminators +
Borsh). A small Rust program built against this crate serializes sample instructions and accounts
with the real types; the Python encoding matches them byte for byte.
