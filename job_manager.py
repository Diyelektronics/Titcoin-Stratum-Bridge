"""
job_manager.py — GBT parsing, coinbase construction, merkle tree, job lifecycle.

Implements SOP sections 5–9 in Python.
"""

import struct
import time
import threading
import logging
import secrets
from dataclasses import dataclass, field
from typing import Optional, List, Dict

from bitcoin_utils import (
    swap_256, bswap_256, gen_hash,
    ser_number, encode_varint,
    diff_from_bits, address_to_script,
)

# ─────────────────────────────────────────────────────────────────────────────
# CONSTANTS  (SOP Appendice B)
# ─────────────────────────────────────────────────────────────────────────────

# 41 fixed bytes that open every coinbase transaction input  (SOP §7.1)
# version(4) + input_count(1) + txid_zeros(32) + vout_ffffffff(4) + script_len_placeholder(1)
SCRIPTSIG_HEADER = bytes.fromhex(
    "01000000"                                                   # version: 1 LE
    "01"                                                         # input count: 1
    "0000000000000000000000000000000000000000"
    "000000000000000000000000"                                   # txid: 32 zero bytes
    "ffffffff"                                                   # vout: coinbase marker
)
# The script_length byte (byte [41]) is appended separately in _build_coinbase
assert len(SCRIPTSIG_HEADER) == 41

# SHA-256 padding for an 80-byte (640-bit) message — precomputed midstate padding
# appended to headerbin[80..111]  (SOP §9.2)
WORK_PADDING = (
    "000000800000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000"
    "80020000"
)


# ─────────────────────────────────────────────────────────────────────────────
# JOB DATA STRUCTURE  (SOP §2.2 — genwork / workbase_t)
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Job:
    # Unique identifiers
    job_id: str          # 16 hex chars, e.g. "0000000000000001"
    numeric_id: int      # raw counter value

    # Header fields (all as 8-char hex strings for mining.notify)
    prevhash: str        # 64 hex — after swap_256 (Stratum wire format)
    bbversion: str       # 8  hex — block version
    nbit: str            # 8  hex — nBits (compact target)
    ntime: str           # 8  hex — current Unix timestamp
    ntime32: int         # ntime as integer

    # Coinbase split (hex strings sent in mining.notify)
    coinb1: str
    coinb2: str
    # Coinbase split (binary, for share reconstruction)
    coinb1bin: bytes
    coinb2bin: bytes

    # Merkle branches (hex list for notify; binary list for validation)
    merkle_branches: List[str]   # 64-hex strings
    merklebin: List[bytes]       # 32-byte binaries

    # Metadata
    height: int
    network_diff: float
    coinbasevalue: int           # total reward in satoshi
    enonce1varlen: int           # bytes
    enonce2varlen: int           # bytes
    tx_count: int                # 1 (coinbase) + len(gbt transactions)
    txn_data: str                # all raw tx hex concatenated

    # 112-byte cached header template (80 B header + 32 B SHA-256 padding)
    headerbin: bytes

    # SegWit
    insert_witness: bool
    witness_data: Optional[str] = None  # "aa21a9ed" + 32-byte-hash, 72 hex chars


# ─────────────────────────────────────────────────────────────────────────────
# JOB MANAGER
# ─────────────────────────────────────────────────────────────────────────────

class JobManager:
    """
    Creates and stores Jobs from getblocktemplate responses.
    Thread-safe — GBT polling runs in a background thread while the asyncio
    event loop serves miners.
    """

    def __init__(self, config, rpc=None):  # rpc kept for API compat but unused here
        self.config = config
        self._lock = threading.Lock()

        # Job store: job_id → Job  (keep last MAX_JOBS to handle stale checks)
        self.jobs: Dict[str, Job] = {}
        self.current_job: Optional[Job] = None
        self.MAX_JOBS = 32

        # Monotonic counters
        self._job_counter = 0
        self._enonce1_limit = 1 << (8 * config.nonce1length)
        self._enonce1_counter = secrets.randbelow(self._enonce1_limit)
        self._enonce1_allocated = 0

        # Tracks the job_id of the last clean (new block) update — used for
        # stale detection: any job whose id < blockchange_id is stale.
        self.blockchange_id = "0000000000000000"

        # Pre-compute pool payout script once (validated in main before we get here)
        try:
            self.payout_script: bytes = address_to_script(config.btcaddress)
            logging.info(f"Pool payout script: {self.payout_script.hex()}")
        except Exception as exc:
            raise ValueError(
                f"Invalid btcaddress {config.btcaddress!r}: {exc}"
            ) from exc

    # ── extranonce1 allocation ────────────────────────────────────────────────
    def next_enonce1(self) -> bytes:
        """Allocate an extranonce1 unique within this server instance."""
        with self._lock:
            if self._enonce1_allocated >= self._enonce1_limit:
                raise RuntimeError("Extranonce1 space exhausted")

            self._enonce1_counter = (
                self._enonce1_counter + 1
            ) % self._enonce1_limit

            self._enonce1_allocated += 1
            val = self._enonce1_counter

        return val.to_bytes(self.config.nonce1length, 'little')
    # ── Low-level builders ──────────

    def _build_merkle_branches(self, txids: List[str]):
        """
        Given a list of txid hex strings in GBT 'display' format, compute
        the Merkle branch hashes that a miner needs to verify their coinbase.

        Returns (branches_hex, branches_bin) where each branch is 32 bytes.
        Implements SOP §8.1–8.4.
        """
        n = len(txids)
        if n == 0:
            return [], []

        # Slot 0 = coinbase placeholder (32 zero bytes)
        # Slots 1..n = txids converted to wire format via bswap_256 (= full reversal)
        hashbin = bytearray(32 * (n + 1))
        for i, txid in enumerate(txids):
            wire = bswap_256(bytes.fromhex(txid))
            hashbin[32 + 32 * i: 32 + 32 * (i + 1)] = wire

        branches_bin: List[bytes] = []
        branches_hex: List[str]  = []

        binleft = n + 1          # number of nodes at current level (incl. coinbase)
        binlen  = binleft * 32

        while binleft > 1:
            # The first non-coinbase node at this level becomes a branch
            branch = bytes(hashbin[32:64])
            branches_bin.append(branch)
            branches_hex.append(branch.hex())

            # Duplicate last node if odd count
            if binleft % 2 == 1:
                hashbin[binlen: binlen + 32] = hashbin[binlen - 32: binlen]
                binlen  += 32
                binleft += 1

            # Hash all pairs: skip coinbase (offset 0), start from offset 32 = first real tx
            # Actually hash ALL pairs: H(hashbin[j] || hashbin[j+32]) → hashbin[i]
            # i starts at 32 (after coinbase slot), j starts at 64
            i_out = 32
            j_in  = 64
            while j_in < binlen:
                pair = bytes(hashbin[j_in: j_in + 64])
                hashbin[i_out: i_out + 32] = gen_hash(pair)
                i_out += 32
                j_in  += 64

            binleft //= 2
            binlen   = binleft * 32

        return branches_hex, branches_bin

    def _build_witness_data(self, witness_hashes: List[str]) -> str:
        """
        Build witness commitment = SHA256d(witness_merkle_root || 0x00*32).
        Returns "aa21a9ed" + 32-byte-commitment as a 72-char hex string.
        Implements SOP §8.5.
        """
        n = len(witness_hashes)
        # Slot 0 = coinbase witness nonce = 32 zero bytes
        hashbin = bytearray(32 * (n + 1))
        for i, h in enumerate(witness_hashes):
            wire = bswap_256(bytes.fromhex(h))
            hashbin[32 + 32 * i: 32 + 32 * (i + 1)] = wire

        binleft = n + 1
        binlen  = binleft * 32

        while binleft > 1:
            if binleft % 2 == 1:
                hashbin[binlen: binlen + 32] = hashbin[binlen - 32: binlen]
                binlen  += 32
                binleft += 1
            new_buf = bytearray(binlen // 2)
            for k in range(0, binlen, 64):
                if k + 64 <= binlen:
                    new_buf[k // 2: k // 2 + 32] = gen_hash(bytes(hashbin[k: k + 64]))
            hashbin[:len(new_buf)] = new_buf
            binleft //= 2
            binlen   = binleft * 32

        witness_root = bytes(hashbin[:32])
        commitment   = gen_hash(witness_root + bytes(32))  # || witness_nonce (32 zeros)
        return "aa21a9ed" + commitment.hex()

    def _build_coinbase(self, height: int, flags: str,
                         coinbase_value: int,
                         insert_witness: bool, witness_data: Optional[str],
                         enonce1varlen: int, enonce2varlen: int):
        """
        Build coinbase1 and coinbase2 following SOP §7.2 exactly.
        Returns (coinb1bin, coinb1hex, coinb2bin, coinb2hex).
        """
        cfg = self.config

        # ── COINB1 ──────────────────────────────────────────────────────────
        # [0..40]  SCRIPTSIG_HEADER (41 fixed bytes)
        # [41]     script_length placeholder (filled after)
        # [42+]    height + flags + timestamp + randomizer + enonce_total_len
        buf = bytearray(SCRIPTSIG_HEADER)   # 41 bytes, buf[41] = 0xff placeholder

        buf.append(0x00)                    # index 41: script_length (overwritten below)

        # Block height in script-integer format
        buf.extend(ser_number(height))

        # Flags from coinbaseaux (usually empty)
        if flags:
            flags_bin = bytes.fromhex(flags)
            buf.append(len(flags_bin))
            buf.extend(flags_bin)
        else:
            buf.append(0x00)

        # Timestamp + nanosecond randomizer (avoids coinbase hash collisions)
        now_sec = int(time.time())
        now_ns  = time.time_ns() % (2 ** 32)
        buf.extend(ser_number(now_sec))
        buf.extend(ser_number(now_ns))

        # Total extranonce length byte (enonce1varlen + enonce2varlen)
        enonce_total = enonce1varlen + enonce2varlen
        buf.append(enonce_total)

        coinb1bin = bytes(buf)

        # Build pool tag magic: [1-byte length] + tag bytes  (SOP §7.2)
        # Replaces the hardcoded "ckpool" — configurable via pool.conf "pooltag"
        tag_bytes     = cfg.pooltag.encode('ascii')[:20]   # cap at 20 bytes
        coinbase_magic = bytes([len(tag_bytes)]) + tag_bytes

        # Compute the coinbase scriptsig length (SOP §7.2, stratifier.c:591):
        # script covers everything from byte 42 of coinb1 through the magic/btcsig
        # in coinb2 (up to but not including the ffffffff sequence terminator).
        magic_len = len(coinbase_magic)
        btcsig_len = 0
        if cfg.btcsig:
            sig_bytes  = cfg.btcsig.encode('ascii')
            btcsig_len = 1 + len(sig_bytes)         # length prefix + content
        script_content_len = (
            (len(coinb1bin) - 42)   # content after the length byte in coinb1
            + enonce_total           # extranonce1 + extranonce2
            + magic_len
            + btcsig_len
        )
        # Write script_length at byte 41
        coinb1bin = bytearray(coinb1bin)
        coinb1bin[41] = script_content_len
        coinb1bin = bytes(coinb1bin)
        coinb1hex = coinb1bin.hex()

        # ── COINB2 ──────────────────────────────────────────────────────────
        buf2 = bytearray()

        # Pool tag: [len] + tag  (e.g. \x0cmypool-name)
        buf2.extend(coinbase_magic)

        # Optional pool tag in coinbase
        if cfg.btcsig:
            sig_bytes = cfg.btcsig.encode('ascii')
            buf2.append(len(sig_bytes))
            buf2.extend(sig_bytes)

        # Sequence — closes the coinbase input
        buf2.extend(b'\xff\xff\xff\xff')

        # Compute output amounts
        donation_amount    = 0
        if cfg.donation > 0.0:
            donation_amount = int(coinbase_value * cfg.donation / 100.0)
        generation_amount  = coinbase_value - donation_amount

        # Output count
        output_count = 1
        if donation_amount > 0:
            output_count += 1
        if insert_witness:
            output_count += 1
        buf2.append(output_count)

        # Output 1: pool generation reward
        buf2.extend(struct.pack('<q', generation_amount))
        buf2.append(len(self.payout_script))
        buf2.extend(self.payout_script)

        # Output 2: donation (optional)
        if donation_amount > 0:
            buf2.extend(struct.pack('<q', donation_amount))
            buf2.append(len(self.payout_script))      # donate to same address
            buf2.extend(self.payout_script)

        # Output 3: witness commitment (SegWit OP_RETURN)
        if insert_witness and witness_data:
            # witness_data = "aa21a9ed" + 32-byte-hash (72 hex chars = 36 bytes)
            witness_bin = bytes.fromhex(witness_data)   # 36 bytes
            # Script: OP_RETURN (6a) + PUSH_36 (24) + 36 bytes
            script = bytes([0x6a, len(witness_bin)]) + witness_bin
            buf2.extend(struct.pack('<q', 0))           # zero satoshis
            buf2.append(len(script))
            buf2.extend(script)

        # Locktime
        buf2.extend(b'\x00\x00\x00\x00')

        coinb2bin = bytes(buf2)
        coinb2hex = coinb2bin.hex()

        return coinb1bin, coinb1hex, coinb2bin, coinb2hex

    def _build_header_template(self, bbversion: str, prevhash: str,
                                ntime: str, nbit: str) -> bytes:
        """
        Pre-assemble the 80-byte block header in 'display' format
        (each field as big-endian hex → bytes), plus 32 bytes SHA-256 padding.
        Merkle root and nonce positions are zeroed — filled at share time.
        Implements SOP §9.2.

        Returns 112 bytes (80 header + 32 workpadding).
        """
        template = (
            bbversion                          # 8  hex  = 4 B  version
            + prevhash                         # 64 hex  = 32 B prevhash (swap_256 applied)
            + '0' * 64                         # 64 hex  = 32 B merkle root placeholder
            + ntime                            # 8  hex  = 4 B  ntime
            + nbit                             # 8  hex  = 4 B  nBits
            + '0' * 8                          # 8  hex  = 4 B  nonce placeholder
            + WORK_PADDING                     # 96 hex  = 48 B SHA-256 padding
        )
        return bytes.fromhex(template)         # 112 bytes

    # ── public API ───────────────────────────────────────────────────────────

    def new_job_from_gbt(self, gbt: dict, clean: bool = False) -> Optional[Job]:
        """
        Build a Job from a raw getblocktemplate dict.
        'clean' = True signals a new block (all old jobs are stale).
        Implements SOP §5, §7, §8, §9.
        """
        try:
            # ── extract header fields ──────────────────────────────────────
            prevhash_raw    = bytes.fromhex(gbt['previousblockhash'])
            prevhash_hex    = swap_256(prevhash_raw).hex()   # SOP §6.1

            version         = gbt['version']
            curtime         = gbt['curtime']
            bits            = gbt['bits']
            height          = gbt['height']
            coinbase_value  = gbt['coinbasevalue']
            flags           = gbt.get('coinbaseaux', {}).get('flags', '')

            bbversion = f"{version:08x}"
            ntime     = f"{curtime:08x}"
            nbit      = bits

            network_diff = diff_from_bits(bits)

            # ── transactions ──────────────────────────────────────────────
            transactions   = gbt.get('transactions', [])
            txids: List[str]         = []
            witness_hashes: List[str]= []
            txn_data_parts: List[str]= []
            has_witness = False

            for tx in transactions:
                txid = tx.get('txid') or tx.get('hash', '')
                tx_hash = tx.get('hash', txid)
                txids.append(txid)
                witness_hashes.append(tx_hash)
                if tx_hash != txid:
                    has_witness = True
                if 'data' in tx:
                    txn_data_parts.append(tx['data'])

            txn_data = ''.join(txn_data_parts)
            tx_count = 1 + len(txids)           # coinbase + all others

            # ── SegWit witness commitment ──────────────────────────────────
            default_wc = gbt.get('default_witness_commitment', None)
            insert_witness = has_witness or bool(default_wc)

            if insert_witness:
                if default_wc:
                    # GBT gives full OP_RETURN script: "6a24aa21a9ed..."
                    witness_data = default_wc[4:] if default_wc.startswith('6a24') else default_wc
                else:
                    witness_data = self._build_witness_data(witness_hashes)
            else:
                witness_data = None

            # ── Merkle branches ───────────────────────────────────────────
            branches_hex, branches_bin = self._build_merkle_branches(txids)

            # ── Coinbase ──────────────────────────────────────────────────
            coinb1bin, coinb1hex, coinb2bin, coinb2hex = self._build_coinbase(
                height, flags, coinbase_value,
                insert_witness, witness_data,
                self.config.nonce1length, self.config.nonce2length,
            )

            # ── Header template ───────────────────────────────────────────
            headerbin = self._build_header_template(bbversion, prevhash_hex, ntime, nbit)

            # ── Create Job ────────────────────────────────────────────────
            with self._lock:
                self._job_counter += 1
                job_id = f"{self._job_counter:016x}"

            job = Job(
                job_id        = job_id,
                numeric_id    = self._job_counter,
                prevhash      = prevhash_hex,
                bbversion     = bbversion,
                nbit          = nbit,
                ntime         = ntime,
                ntime32       = curtime,
                coinb1        = coinb1hex,
                coinb2        = coinb2hex,
                coinb1bin     = coinb1bin,
                coinb2bin     = coinb2bin,
                merkle_branches = branches_hex,
                merklebin     = branches_bin,
                height        = height,
                network_diff  = network_diff,
                coinbasevalue = coinbase_value,
                enonce1varlen = self.config.nonce1length,
                enonce2varlen = self.config.nonce2length,
                tx_count      = tx_count,
                txn_data      = txn_data,
                headerbin     = headerbin,
                insert_witness= insert_witness,
                witness_data  = witness_data,
            )

            with self._lock:
                self.jobs[job_id] = job
                # Evict oldest entries beyond MAX_JOBS
                if len(self.jobs) > self.MAX_JOBS:
                    oldest = min(self.jobs)
                    del self.jobs[oldest]
                self.current_job = job
                if clean:
                    self.blockchange_id = job_id

            logging.info(
                f"New job {job_id}: height={height}, "
                f"net_diff={network_diff:.4f}, txns={len(txids)}, "
                f"segwit={insert_witness}, clean={clean}"
            )
            return job

        except Exception as exc:
            logging.error(f"Failed to build job from GBT: {exc}", exc_info=True)
            return None

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self.jobs.get(job_id)

    def is_stale(self, job_id: str) -> bool:
        """True if this job belongs to a previous block."""
        with self._lock:
            return job_id < self.blockchange_id
