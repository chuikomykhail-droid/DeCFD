"""Devnet helper: deployment config, the test token, local wallets, balances, funding.

    python orchestrator_py/devnet.py setup <PROGRAM_ID>   # once, after deploying the program
    python orchestrator_py/devnet.py mint                 # once: a test token with USDC's 6 decimals
    python orchestrator_py/devnet.py status               # addresses and balances of the local wallets
    python orchestrator_py/devnet.py airdrop [SOL]        # ask the devnet faucet for SOL (rate-limited)
    python orchestrator_py/devnet.py fund <PUBKEY> [--sol 0.02] [--tokens 400]   # top up, e.g. a remote miner

The network pays in an SPL token. On mainnet that is USDC; on devnet it is a test mint whose
mint authority is the client wallet, so the client can hand out tokens for stakes and budgets.
1 token in the orchestrator = 0.01 of it. Wallets are keypair files in .keys/ (gitignored):
client, verifier, miner-N, node-<name>.
"""
import argparse
import glob
import json
import os
import sys

from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from network.solana_ledger import DEPLOYMENT, KEYS_DIR, UNITS_PER_TOKEN, load_deployment, load_keypair
from network.solana_rpc import DEVNET, RpcClient, RpcError
from network.spl_token import (MINT_SIZE, USDC_MAINNET, ata, create_ata_idempotent, create_mint, decode_mint, mint_to,
                               transfer as token_transfer)

FAUCET = "https://faucet.solana.com"


def save_deployment(dep):
    os.makedirs(os.path.dirname(DEPLOYMENT), exist_ok=True)
    with open(DEPLOYMENT, "w") as f:
        json.dump(dep, f, indent=2)


def send(rpc, ixs, payer, extra_signers=()):
    bh = rpc.latest_blockhash()
    tx = Transaction([payer] + list(extra_signers), Message.new_with_blockhash(ixs, payer.pubkey(), bh), bh)
    sig = rpc.send(bytes(tx))
    rpc.wait([sig])
    return sig


def cmd_setup(args):
    rpc = RpcClient(args.rpc)
    got = rpc.call("getAccountInfo", [args.program_id, {"encoding": "base64"}])["value"]
    if not got or not got.get("executable"):
        sys.exit(f"{args.program_id} is not a deployed program on {args.rpc}")
    old = load_deployment() if os.path.exists(DEPLOYMENT) else {}
    dep = {"cluster": "devnet", "rpc": args.rpc, "program_id": args.program_id}
    if old.get("mint"):
        dep["mint"] = old["mint"]
    save_deployment(dep)
    client = load_keypair("client")
    print(f"Saved {DEPLOYMENT}")
    print(f"Client wallet: {client.pubkey()}  balance {rpc.balance(client.pubkey()) / 1e9:.3f} SOL")
    print(f"Fund it with ~1 SOL: python orchestrator_py/devnet.py airdrop  (or {FAUCET})")
    if not dep.get("mint"):
        print("Then create the test token: python orchestrator_py/devnet.py mint")


def cmd_mint(args):
    """Create the devnet test token (6 decimals, like USDC) with the client wallet as mint authority."""
    dep = load_deployment()
    rpc = RpcClient(dep["rpc"])
    if dep.get("mint") and not args.new:
        print(f"Test token already set: {dep['mint']} (pass --new to make another)")
        return
    client = load_keypair("client")
    mint = Keypair()
    send(rpc, create_mint(client.pubkey(), mint.pubkey(), client.pubkey(), rpc.rent_exempt(MINT_SIZE)), client, [mint])
    dep["mint"] = str(mint.pubkey())
    save_deployment(dep)
    print(f"Test token {mint.pubkey()} (6 decimals), mint authority {client.pubkey()}; saved in {DEPLOYMENT}")


def cmd_status(args):
    dep = load_deployment()
    rpc = RpcClient(dep["rpc"])
    print(f"Program {dep['program_id']} on {dep['cluster']}")
    mint = dep.get("mint")
    if mint:
        got = rpc.account(mint)
        info = decode_mint(got[0]) if got else {}
        print(f"Token {mint}{' (USDC)' if mint == str(USDC_MAINNET) else ''}, "
              f"supply {info.get('supply', 0) / UNITS_PER_TOKEN:g} tokens, mint authority {info.get('authority')}")
    for path in sorted(glob.glob(os.path.join(KEYS_DIR, "*.json"))):
        label = os.path.splitext(os.path.basename(path))[0]
        pk = load_keypair(label, create=False).pubkey()
        tokens = f"  {rpc.token_balance(ata(pk, mint)) / UNITS_PER_TOKEN:>10g} tokens" if mint else ""
        print(f"  {label:<14} {pk}  {rpc.balance(pk) / 1e9:.4f} SOL{tokens}")


def cmd_airdrop(args):
    dep = load_deployment()
    rpc = RpcClient(dep["rpc"])
    pk = load_keypair("client").pubkey()
    try:
        sig = rpc.airdrop(pk, int(args.sol * 1e9))
        rpc.wait([sig])
        print(f"Airdropped {args.sol} SOL to {pk}; balance {rpc.balance(pk) / 1e9:.3f} SOL")
    except RpcError as e:
        print(f"The RPC faucet refused ({e}).\nUse the web faucet instead: {FAUCET}  address: {pk}")


def fund_wallet(rpc, client, to, sol=0.0, tokens=0.0, mint=None):
    """Top `to` up to `sol` SOL (rent and fees) and `tokens` tokens (a stake) from the client
    keypair. Tokens are minted when the client holds the mint authority (the devnet test token),
    otherwise sent from its own token account. Returns (lamports, token base units) held after."""
    to = Pubkey.from_string(str(to))
    me = client.pubkey()
    ixs = []
    have = rpc.balance(to)
    if have < int(sol * 1e9):
        ixs.append(transfer(TransferParams(from_pubkey=me, to_pubkey=to, lamports=int(sol * 1e9) - have)))
    units = 0
    if tokens:
        mint = Pubkey.from_string(str(mint))
        dest = ata(to, mint)
        units = rpc.token_balance(dest)
        short = int(tokens * UNITS_PER_TOKEN) - units
        if short > 0:
            ixs.append(create_ata_idempotent(me, to, mint))
            got = rpc.account(mint)
            if got and decode_mint(got[0])["authority"] == str(me):
                ixs.append(mint_to(mint, dest, me, short))
            else:
                ixs.append(token_transfer(ata(me, mint), dest, me, short))
    if ixs:
        send(rpc, ixs, client)
        have = rpc.balance(to)
        units = rpc.token_balance(ata(to, mint)) if tokens else 0
    return have, units


def cmd_fund(args):
    dep = load_deployment()
    if args.tokens and not dep.get("mint"):
        sys.exit("No test token yet: python orchestrator_py/devnet.py mint")
    rpc = RpcClient(dep["rpc"])
    lamports, units = fund_wallet(rpc, load_keypair("client"), args.pubkey, args.sol, args.tokens, dep.get("mint"))
    print(f"{args.pubkey} has {lamports / 1e9:.4f} SOL" + (f" and {units / UNITS_PER_TOKEN:g} tokens" if args.tokens else ""))


def main():
    ap = argparse.ArgumentParser(description="DeCFD devnet helper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("setup", help="save the deployed program id")
    p.add_argument("program_id")
    p.add_argument("--rpc", default=DEVNET)
    p.set_defaults(fn=cmd_setup)
    p = sub.add_parser("mint", help="create the devnet test token (6 decimals, like USDC)")
    p.add_argument("--new", action="store_true", help="replace an existing test token")
    p.set_defaults(fn=cmd_mint)
    sub.add_parser("status", help="wallet addresses and balances").set_defaults(fn=cmd_status)
    p = sub.add_parser("airdrop", help="request devnet SOL for the client wallet")
    p.add_argument("sol", nargs="?", type=float, default=1.0)
    p.set_defaults(fn=cmd_airdrop)
    p = sub.add_parser("fund", help="top a wallet up with SOL and/or tokens from the client wallet")
    p.add_argument("pubkey")
    p.add_argument("--sol", type=float, default=0.02, help="SOL for rent and fees (default 0.02; 0 for none)")
    p.add_argument("--tokens", type=float, default=0, help="tokens for its token account (a stake)")
    p.set_defaults(fn=cmd_fund)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
