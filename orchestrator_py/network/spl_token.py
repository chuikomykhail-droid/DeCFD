"""The few SPL Token instructions the network needs, encoded by hand (no spl library).

The program pays in an SPL token: USDC on mainnet, a test mint with USDC's 6 decimals on
devnet. Wallets hold it in their associated token accounts (ATAs).
"""
import struct

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM_PROGRAM
from solders.system_program import CreateAccountParams, create_account

TOKEN_PROGRAM = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
USDC_MAINNET = Pubkey.from_string("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")
DECIMALS = 6
MINT_SIZE = 82
TOKEN_ACCOUNT_SIZE = 165


def _key(v):
    return v if isinstance(v, Pubkey) else Pubkey.from_string(str(v))


def ata(owner, mint):
    """The associated token account of `owner` for `mint`."""
    return Pubkey.find_program_address([bytes(_key(owner)), bytes(TOKEN_PROGRAM), bytes(_key(mint))], ATA_PROGRAM)[0]


def create_ata_idempotent(payer, owner, mint):
    """Create `owner`'s ATA if it does not exist; a no-op if it does."""
    return Instruction(ATA_PROGRAM, bytes([1]), [
        AccountMeta(_key(payer), True, True), AccountMeta(ata(owner, mint), False, True),
        AccountMeta(_key(owner), False, False), AccountMeta(_key(mint), False, False),
        AccountMeta(SYSTEM_PROGRAM, False, False), AccountMeta(TOKEN_PROGRAM, False, False)])


def create_mint(payer, mint, authority, rent_lamports, decimals=DECIMALS):
    """Two instructions: allocate the mint account, then InitializeMint2 (no freeze authority)."""
    alloc = create_account(CreateAccountParams(from_pubkey=_key(payer), to_pubkey=_key(mint), lamports=rent_lamports,
                                               space=MINT_SIZE, owner=TOKEN_PROGRAM))
    init = Instruction(TOKEN_PROGRAM, bytes([20, decimals]) + bytes(_key(authority)) + bytes([0]),
                       [AccountMeta(_key(mint), False, True)])
    return [alloc, init]


def mint_to(mint, dest, authority, amount):
    return Instruction(TOKEN_PROGRAM, bytes([7]) + struct.pack("<Q", amount), [
        AccountMeta(_key(mint), False, True), AccountMeta(_key(dest), False, True),
        AccountMeta(_key(authority), True, False)])


def transfer(source, dest, owner, amount):
    return Instruction(TOKEN_PROGRAM, bytes([3]) + struct.pack("<Q", amount), [
        AccountMeta(_key(source), False, True), AccountMeta(_key(dest), False, True),
        AccountMeta(_key(owner), True, False)])


def decode_mint(data):
    """{"authority": str or None, "supply": int, "decimals": int} from a mint account's data."""
    has_auth = struct.unpack_from("<I", data, 0)[0] == 1
    return {"authority": str(Pubkey(data[4:36])) if has_auth else None,
            "supply": struct.unpack_from("<Q", data, 36)[0], "decimals": data[44]}
