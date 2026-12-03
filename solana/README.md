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

## Deploying with Solana Playground (no local toolchain)

1. Open https://beta.solpg.io, create a project with the **Anchor (Rust)** framework.
2. Replace `src/lib.rs` with `programs/decfd/src/lib.rs` from this folder.
3. Create a Playground wallet (bottom-left) and keep its backup file: it is the program's upgrade authority.
4. Get devnet SOL: `solana airdrop 2` in the Playground terminal, or https://faucet.solana.com. Deploying takes ~3 SOL.
5. **Build**, then **Deploy**. Playground writes the program id into `declare_id!`.
6. Locally: `python orchestrator_py/devnet.py setup <PROGRAM_ID>`, fund the client wallet it prints
   (`solana transfer <ADDRESS> 1 --allow-unfunded-recipient` in the Playground terminal), then
   `python orchestrator_py/devnet.py mint` (the test token) and
   `python orchestrator_py/app.py --ledger devnet --pop 8 --gen 8`.

## Building locally

`Cargo.lock` pins two crates that a fresh resolve of anchor-spl 0.30 gets wrong:
`spl-type-length-value` 0.4.5 depends on an older `spl-discriminator` than the rest of the
spl crates (the build fails with "SplDiscriminate is not satisfied"), and `solana-zk-token-sdk`
2.x would pull a second `solana-program`. The lock keeps 0.4.3 and 1.18.26.

The IDL without the Anchor CLI (any OS with Rust):

```
cd solana/programs/decfd
set ANCHOR_IDL_BUILD_PROGRAM_PATH=%CD%
set ANCHOR_IDL_BUILD_RESOLUTION=TRUE
set ANCHOR_IDL_BUILD_SKIP_LINT=TRUE
cargo test __anchor_private_print_idl --features idl-build -- --show-output --quiet > idl.out
```

`idl.out` holds the program, address and error sections that `anchor build` merges into
`idl/decfd.json`. [`tests/test_solana_usdc.py`](../tests/test_solana_usdc.py) runs a whole job
through the Python client and checks every instruction it sends against that file: accounts,
order, signer and writable flags, PDAs and account layouts.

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
