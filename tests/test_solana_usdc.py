"""The Python client against the program's IDL (solana/idl/decfd.json, generated from lib.rs).

The client encodes instructions by hand, so a wrong account order or a missing signer would only
show up as a failed transaction on devnet. Here every instruction a full job sends is checked
against the IDL: the number and order of accounts, signer and writable flags, fixed program
addresses, and the PDAs whose seeds the IDL spells out. Account layouts are checked the same way.
"""
import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "orchestrator_py"))

from solders.keypair import Keypair  # noqa: E402
from solders.pubkey import Pubkey  # noqa: E402

from network import spl_token  # noqa: E402
from network.solana_ledger import (CONFIG_SIZE, SolanaLedger, SolanaWallet, decode_config,  # noqa: E402
                                   ix_discriminator)

IDL_PATH = os.path.join(os.path.dirname(__file__), "..", "solana", "idl", "decfd.json")
PROGRAM = Pubkey.from_string("5ChZDUU3RrNuUBHUBfNgFhj44bNoq5VRQ7cTXwrLrQPC")
BORSH_SIZE = {"pubkey": 32, "u64": 8, "i64": 8, "u32": 4, "u16": 2, "u8": 1, "f64": 8}


def load_idl():
    with open(IDL_PATH, encoding="utf-8") as f:
        return json.load(f)


class FakeRpc:
    """Balances and accounts the ledger reads while funding wallets; nothing is sent."""
    def __init__(self, mint_authority):
        self.mint_authority = mint_authority

    def balance(self, pubkey):
        return 2_000_000_000 if pubkey == self.mint_authority else 0

    def token_balance(self, account):
        return 0

    def account(self, pubkey):
        data = struct.pack("<I", 1) + bytes(Pubkey.from_string(self.mint_authority)) + struct.pack("<Q", 0) + bytes([6, 1])
        return data + bytes(spl_token.MINT_SIZE - len(data)), 1_461_600


def recording_ledger(log_dir, client):
    mint = Keypair().pubkey()
    led = SolanaLedger(log_dir, program_id=str(PROGRAM), rpc_url="http://localhost:1", mint=str(mint),
                       network_id=7)
    led.rpc = FakeRpc(client.pubkey)
    led.sent = []

    def send(ixs, signers, payer):
        led.sent.append(list(ixs))
        return f"sig{len(led.sent)}"
    led._send = send
    led._sync = lambda: None
    return led


def run_job(led, client, verifier, miners):
    """One small job through every instruction: two tasks paid, one slashed."""
    led.initialize(client, verifier.pubkey, 200, 5_000, 5_000)
    led.airdrop(client.pubkey, 10_000)
    led.airdrop(verifier.pubkey, 0)
    for m in miners:
        led.airdrop(m.pubkey, 400)
        led.register_miner(m, m.label, 400)
    led.create_job(client, "job-1", 1_000, 100, "ab" * 32)
    for i, m in enumerate(miners + miners[:1]):
        led.create_task(client, "job-1", f"g0-t{i:04d}", "cd" * 32, 0, params=[1.0] * 8, assigned=m.pubkey)
        led.submit_result(m, f"g0-t{i:04d}", "ee" * 32, result=[0.0] * 4)
    led.resolve_challenge(verifier, "g0-t0000", "ee" * 32)      # match: verified
    led.resolve_challenge(verifier, "g0-t0001", "ff" * 32)      # mismatch: slashed
    led.settle_task(client, "g0-t0000")
    led.tasks["g0-t0002"]["submitted_at"] = 0                   # its challenge window has passed
    led.settle_task(client, "g0-t0002")
    led.create_task(client, "job-1", "g0-t0003", "cd" * 32, 0, params=[1.0] * 8)
    led.cancel_task(client, "g0-t0003")
    led.close_job(client, "job-1")


def seed_bytes(seed, keys):
    """Bytes of one IDL seed, or None for seeds that need instruction args or account data."""
    if seed["kind"] == "const":
        return bytes(seed["value"])
    if seed["kind"] == "account" and "." not in seed["path"] and seed["path"] in keys:
        return bytes(keys[seed["path"]])
    return None


class IdlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(IDL_PATH):
            raise unittest.SkipTest("solana/idl/decfd.json not generated")
        cls.idl = load_idl()
        cls.by_disc = {bytes(ix["discriminator"]): ix for ix in cls.idl["instructions"]}
        client = SolanaWallet(Keypair(), "client")
        verifier = SolanaWallet(Keypair(), "verifier")
        miners = [SolanaWallet(Keypair(), "honest"), SolanaWallet(Keypair(), "cheat")]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            led = recording_ledger(d, client)
            try:
                run_job(led, client, verifier, miners)
            finally:
                led._log.close()
        cls.led = led
        cls.program_ixs = [ix for tx in led.sent for ix in tx if ix.program_id == PROGRAM]

    def test_every_instruction_was_exercised(self):
        sent = {self.by_disc[bytes(ix.data[:8])]["name"] for ix in self.program_ixs}
        self.assertEqual(sent, {ix["name"] for ix in self.idl["instructions"]})

    def test_discriminators(self):
        for ix in self.idl["instructions"]:
            self.assertEqual(ix_discriminator(ix["name"]), bytes(ix["discriminator"]), ix["name"])

    def test_accounts_match_the_idl(self):
        for ix in self.program_ixs:
            spec = self.by_disc[bytes(ix.data[:8])]
            name = spec["name"]
            self.assertEqual(len(ix.accounts), len(spec["accounts"]), f"{name}: number of accounts")
            keys = {}
            for meta, acc in zip(ix.accounts, spec["accounts"]):
                where = f"{name}.{acc['name']}"
                self.assertEqual(meta.is_signer, bool(acc.get("signer")), f"{where}: signer")
                self.assertEqual(meta.is_writable, bool(acc.get("writable")), f"{where}: writable")
                if "address" in acc:
                    self.assertEqual(str(meta.pubkey), acc["address"], f"{where}: address")
                keys[acc["name"]] = meta.pubkey
            for meta, acc in zip(ix.accounts, spec["accounts"]):
                seeds = [seed_bytes(s, keys) for s in acc.get("pda", {}).get("seeds", [])]
                if seeds and None not in seeds and "program" not in acc["pda"]:
                    want = Pubkey.find_program_address(seeds, PROGRAM)[0]
                    self.assertEqual(meta.pubkey, want, f"{name}.{acc['name']}: PDA")

    def test_token_accounts_are_the_wallets_own(self):
        """Stakes come from, and rewards and refunds go to, the wallet's associated token account."""
        mint = self.led.mint
        for ix in self.program_ixs:
            spec = self.by_disc[bytes(ix.data[:8])]
            keys = {acc["name"]: meta.pubkey for meta, acc in zip(ix.accounts, spec["accounts"])}
            for token_acc, owner in (("authority_token", "authority"), ("client_token", "client"),
                                     ("verifier_token", "verifier")):
                if token_acc in keys:
                    self.assertEqual(keys[token_acc], spl_token.ata(keys[owner], mint), f"{spec['name']}.{token_acc}")

    def test_config_layout(self):
        types = {t["name"]: t for t in self.idl["types"]}
        fields = types["Config"]["type"]["fields"]
        self.assertEqual(CONFIG_SIZE, 8 + sum(BORSH_SIZE[f["type"]] for f in fields))
        values = {"pubkey": lambda i: bytes(Keypair().pubkey()), "u64": lambda i: struct.pack("<Q", 1000 + i),
                  "i64": lambda i: struct.pack("<q", -i), "u16": lambda i: struct.pack("<H", 10 + i),
                  "u8": lambda i: bytes([i])}
        raw = {f["name"]: values[f["type"]](i) for i, f in enumerate(fields)}
        data = bytes(8) + b"".join(raw[f["name"]] for f in fields)
        got = decode_config(data)
        for name in ("admin", "verifier", "mint"):
            self.assertEqual(got[name], str(Pubkey(raw[name])), name)
        for name, fmt in (("network_id", "<Q"), ("min_stake", "<Q"), ("treasury", "<Q"), ("challenge_window", "<q"),
                          ("slash_bps", "<H"), ("verifier_share_bps", "<H")):
            self.assertEqual(got[name], struct.unpack(fmt, raw[name])[0], name)

    def test_unchanged_layouts(self):
        """Miner, Job and Task keep their v1 layouts: miners filter tasks by fixed offsets."""
        types = {t["name"]: t for t in self.idl["types"]}

        def size(t):
            total = 0
            for f in types[t]["type"]["fields"]:
                ty = f["type"]
                if isinstance(ty, dict) and "array" in ty:
                    total += BORSH_SIZE[ty["array"][0]] * ty["array"][1]
                elif ty == "string":
                    total += 4 + 16
                else:
                    total += BORSH_SIZE[ty]
            return 8 + total
        from network.solana_ledger import MINER_SIZE, TASK_SIZE
        self.assertEqual(size("Task"), TASK_SIZE)
        self.assertEqual(size("Miner"), MINER_SIZE)


class TokenEncodingTest(unittest.TestCase):
    def test_spl_instruction_bytes(self):
        a, b, c = (Keypair().pubkey() for _ in range(3))
        ix = spl_token.mint_to(a, b, c, 1_000_000)
        self.assertEqual(bytes(ix.data), bytes([7]) + (1_000_000).to_bytes(8, "little"))
        self.assertEqual([(m.is_signer, m.is_writable) for m in ix.accounts], [(False, True), (False, True), (True, False)])
        ix = spl_token.transfer(a, b, c, 5)
        self.assertEqual(bytes(ix.data), bytes([3]) + (5).to_bytes(8, "little"))
        init = spl_token.create_mint(a, b, c, 1_461_600)[1]
        self.assertEqual(bytes(init.data), bytes([20, 6]) + bytes(c) + bytes([0]))

    def test_ata_is_deterministic_and_off_curve(self):
        owner, mint = Keypair().pubkey(), Keypair().pubkey()
        self.assertEqual(spl_token.ata(owner, mint), spl_token.ata(str(owner), str(mint)))
        self.assertFalse(spl_token.ata(owner, mint).is_on_curve())
        self.assertNotEqual(spl_token.ata(owner, mint), spl_token.ata(mint, owner))


if __name__ == "__main__":
    unittest.main()
