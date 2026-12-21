#!/usr/bin/env python3
"""
stratum_server.py â€” Bitcoin Stratum v1 Mining Pool Server

Implements the complete Stratum protocol as documented in
SOP: Come Costruire un Mining Pool da Zero (ckpool-palladium analysis).

Architecture (single process, async I/O):
  â€¢ asyncio TCP server  â€” handles all miner connections
  â€¢ GBT poller task     â€” polls bitcoind every blockpoll ms
  â€¢ Per-client state    â€” subscribed / authorised / difficulty / extranonce1

Usage:
    python stratum_server.py [pool.conf]
"""

import asyncio
import base64
import http.client
import json
import logging
import os
import random
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from bitcoin_utils import (
    diff_from_hash, diff_from_bits,
    flip_32, flip_80, gen_hash, sha256d,
    encode_varint, swap_256, bswap_256,
    address_to_script,
)
from job_manager import Job, JobManager


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# CONFIGURATION  (SOP Â§1)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@dataclass
class Config:
    # bitcoind RPC
    btcd_url:  str = "127.0.0.1:8538"
    btcd_auth: str = "rpcuser"
    btcd_pass: str = "rpcpassword"

    # Pool identity
    btcaddress: str = ""
    pooltag:    str = "DIY-EleKtronics"   # short tag embedded before btcsig in coinbase
    btcsig:     str = "/DIY EleKtronics/"
    donation:   float = 0.0

    # Extranonce sizes
    nonce1length: int = 4
    nonce2length: int = 8

    # Stratum bind addresses
    serverurl: List[str] = field(default_factory=lambda: ["127.0.0.1:3334"])

    # Difficulty parameters
    mindiff:    float = 1
    startdiff:  float = 512
    maxdiff:    float = 0        # 0 = unlimited
    highdiff:   float = 1000000
    update_interval: int = 30  # seconds between forced job refreshes
    version_mask: int = 0x1fffe000

    # Polling
    blockpoll: int = 100       # ms between GBT polls
    zmqblock: str  = "tcp://127.0.0.1:28332"
    logdir:   str  = "logs"

    @classmethod
    def from_file(cls, path: str) -> "Config":
        with open(path) as fh:
            data = json.load(fh)
        cfg = cls()
        if data.get('btcd'):
            n = data['btcd'][0]
            cfg.btcd_url  = n.get('url',  cfg.btcd_url)
            cfg.btcd_auth = n.get('auth', cfg.btcd_auth)
            cfg.btcd_pass = n.get('pass', cfg.btcd_pass)
        cfg.btcaddress      = data.get('btcaddress',      cfg.btcaddress)
        cfg.pooltag         = data.get('pooltag',         cfg.pooltag)
        cfg.btcsig          = data.get('btcsig',          cfg.btcsig)
        cfg.donation        = float(data.get('donation',  cfg.donation))
        cfg.nonce1length    = data.get('nonce1length',    cfg.nonce1length)
        cfg.nonce2length    = data.get('nonce2length',    cfg.nonce2length)
        cfg.serverurl       = data.get('serverurl',       cfg.serverurl)
        if isinstance(cfg.serverurl, str):
            cfg.serverurl = [cfg.serverurl]
        cfg.mindiff         = data.get('mindiff',         cfg.mindiff)
        cfg.startdiff       = data.get('startdiff',       cfg.startdiff)
        cfg.maxdiff         = data.get('maxdiff',         cfg.maxdiff)
        cfg.highdiff        = data.get('highdiff',        cfg.highdiff)
        cfg.update_interval = data.get('update_interval', cfg.update_interval)
        if 'version_mask' in data:
            cfg.version_mask = int(data['version_mask'], 16)
        cfg.blockpoll       = data.get('blockpoll',       cfg.blockpoll)
        cfg.zmqblock        = data.get('zmqblock',        cfg.zmqblock)
        cfg.logdir          = data.get('logdir',          cfg.logdir)

        # â”€â”€ Environment variable overrides (credentials stay out of the file) â”€â”€
        # Useful for Docker / CI: POOL_BTCD_PASS=secret python stratum_server.py
        _env = os.environ.get
        if _env('POOL_BTCD_URL'):      cfg.btcd_url  = _env('POOL_BTCD_URL')
        if _env('POOL_BTCD_AUTH'):     cfg.btcd_auth = _env('POOL_BTCD_AUTH')
        if _env('POOL_BTCD_PASS'):     cfg.btcd_pass = _env('POOL_BTCD_PASS')
        if _env('POOL_BTCADDRESS'):    cfg.btcaddress = _env('POOL_BTCADDRESS')

        return cfg


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# BITCOIN RPC CLIENT  (SOP Â§5.1)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class BitcoinRPC:
    """Thread-safe synchronous JSON-RPC client for bitcoind (HTTP 1.0, Basic Auth)."""

    def __init__(self, url: str, auth: str, password: str):
        parts         = url.rsplit(':', 1)
        self.host     = parts[0]
        self.port     = int(parts[1]) if len(parts) > 1 else 8538
        cred          = base64.b64encode(f"{auth}:{password}".encode()).decode()
        self._headers = {
            'Authorization': f'Basic {cred}',
            'Content-Type':  'application/json',
        }
        self._seq  = 0
        self._lock = threading.Lock()

    def call(self, method: str, params=None):
        if params is None:
            params = []
        with self._lock:
            self._seq += 1
            req_id = self._seq
        payload = json.dumps({"method": method, "params": params, "id": req_id})
        conn = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            conn.request('POST', '/', payload, self._headers)
            resp = conn.getresponse()
            body = resp.read().decode()
            result = json.loads(body)
            if result.get('error'):
                raise RuntimeError(f"RPC error [{method}]: {result['error']}")
            return result.get('result')
        finally:
            conn.close()

    def getblocktemplate(self) -> dict:
        return self.call("getblocktemplate", [{
            "capabilities": ["coinbasetxn", "workid", "coinbase/append"],
            "rules": ["segwit"],
        }])

    def submitblock(self, block_hex: str):
        return self.call("submitblock", [block_hex])


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# SHARE VALIDATION  (SOP Â§14)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class ShareValidator:
    """
    Reconstructs the full block header from a miner's share submission,
    computes its double-SHA256, and checks difficulty.
    """

    def __init__(self, config: Config, rpc: BitcoinRPC):
        self.config = config
        self.rpc    = rpc
        self._seen: Set[bytes] = set()
        self._lock  = threading.Lock()

    def _is_duplicate(self, hash32: bytes) -> bool:
        with self._lock:
            if hash32 in self._seen:
                return True
            self._seen.add(hash32)
            # Prune to avoid unbounded growth
            if len(self._seen) > 200_000:
                lst = list(self._seen)
                self._seen = set(lst[-150_000:])
            return False

    def validate(self, client: "StratumClient", job: Job,
                 nonce2_hex: str, ntime_hex: str,
                 nonce_hex: str, version_mask_hex: Optional[str] = None
                 ) -> tuple:
        """
        Returns (accepted: bool, error: str|None, share_diff: float, is_block: bool).

        Implements SOP Â§14.1 steps 1â€“5 and Â§14.2 (duplicate check).
        """
        cfg = self.config

        # â”€â”€ parameter validation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if len(nonce2_hex) != job.enonce2varlen * 2:
            return False, "invalid nonce2 length", 0.0, False

        try:
            ntime32 = int(ntime_hex, 16)
        except ValueError:
            return False, "invalid ntime", 0.0, False

        if ntime32 < job.ntime32:
            return False, "ntime before job time", 0.0, False
        if ntime32 > job.ntime32 + 7000:
            return False, "ntime too far in future", 0.0, False

        version_mask = 0
        if version_mask_hex:
            try:
                version_mask = int(version_mask_hex, 16)
            except ValueError:
                return False, "invalid version mask", 0.0, False
            if version_mask & ~cfg.version_mask:
                return False, "version mask bits not allowed", 0.0, False

        # â”€â”€ Step 1: reconstruct coinbase  (SOP Â§14.1 step 1) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        try:
            nonce2_bin = bytes.fromhex(nonce2_hex)
        except ValueError:
            return False, "invalid nonce2 hex", 0.0, False

        coinbase = (
            job.coinb1bin
            + client.enonce1_bin
            + nonce2_bin
            + job.coinb2bin
        )

        # â”€â”€ Step 2: compute merkle root  (SOP Â§14.1 step 2) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        merkle = gen_hash(coinbase)
        for branch in job.merklebin:
            merkle = gen_hash(merkle + branch)
        # flip_32 for insertion into the 'display-format' header cache
        merkle_for_header = flip_32(merkle)

        # â”€â”€ Step 3: build block header  (SOP Â§14.1 step 3) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # Start from the 80-byte cached template (display format)
        header = bytearray(job.headerbin[:80])

        # Insert merkle root at offset 36
        header[36:68] = merkle_for_header

        # Apply BIP-320 version bits (OR onto the version field at offset 0)
        if version_mask:
            vm_be = struct.pack('>I', version_mask)
            for k in range(4):
                header[k] |= vm_be[k]

        # Insert ntime at offset 68 (big-endian in display format â†’ LE after flip_80)
        struct.pack_into('>I', header, 68, ntime32)

        # Insert nonce at offset 76 (miner sends 8 hex chars = 4 bytes big-endian)
        try:
            nonce_bin = bytes.fromhex(nonce_hex)
            if len(nonce_bin) != 4:
                return False, "invalid nonce length", 0.0, False
        except ValueError:
            return False, "invalid nonce hex", 0.0, False
        header[76:80] = nonce_bin

        # â”€â”€ Step 4: double-SHA256  (SOP Â§14.1 step 4) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        # flip_80 converts display format â†’ wire format, then hash
        wire_header  = flip_80(bytes(header))
        block_hash   = sha256d(wire_header)

        # â”€â”€ Step 5: duplicate check  (SOP Â§14.2) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if self._is_duplicate(block_hash):
            return False, "duplicate share", 0.0, False

        # â”€â”€ Step 6: compute share difficulty â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        share_diff = diff_from_hash(block_hash)

        # â”€â”€ Step 7: block solve?  (SOP Â§14.1 step 5 / Â§15.1) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        is_block = share_diff >= job.network_diff
        if is_block:
            logging.warning(
                f"*** BLOCK SOLVED! height={job.height}, "
                f"share_diff={share_diff:.2f}, net_diff={job.network_diff:.4f} ***"
            )
            self._submit_block(wire_header, coinbase, job)

        # â”€â”€ Step 8: meets client difficulty? â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if share_diff < client.difficulty:
            return False, f"low difficulty (got {share_diff:.2f}, need {client.difficulty})", share_diff, is_block

        return True, None, share_diff, is_block

    def _submit_block(self, wire_header: bytes, coinbase: bytes, job: Job):
        """Assemble complete serialised block and call submitblock.  (SOP Â§15.2)"""
        try:
            # block = header(80B) + varint(tx_count) + coinbase_raw + all_txns_raw
            txns_bin = bytes.fromhex(job.txn_data) if job.txn_data else b''
            block_bin = (
                wire_header
                + encode_varint(job.tx_count)
                + coinbase
                + txns_bin
            )
            block_hex = block_bin.hex()
            logging.info(f"Submitting block to bitcoind ({len(block_bin)} bytes)â€¦")
            result = self.rpc.submitblock(block_hex)
            if result is None:
                logging.warning("*** Block accepted by bitcoind! ***")
            else:
                logging.warning(f"submitblock returned: {result!r}")
        except Exception as exc:
            logging.error(f"Block submission failed: {exc}", exc_info=True)


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# STRATUM CLIENT STATE  (SOP Â§2.3 â€” stratum_instance_t)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class StratumClient:
    def __init__(self, cid: int,
                 reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter,
                 config: Config):
        self.client_id  = cid
        self.reader     = reader
        self.writer     = writer

        addr = writer.get_extra_info('peername')
        self.address = f"{addr[0]}:{addr[1]}" if addr else "unknown"

        self.subscribed  = False
        self.authorized  = False
        self.workername: Optional[str] = None
        self.password:   Optional[str] = None

        # Assigned extranonce1
        self.enonce1_bin: bytes = b''
        self.enonce1_hex: str   = ''

        # Difficulty tracking  (SOP Â§16)
        self.difficulty = config.startdiff
        self.best_diff    = 0.0
        self.share_times: List[float] = []

        # Session id for reconnect (SOP Â§10.3)
        self.session_id = random.randint(0, 0xffffffff)

        self._send_lock = asyncio.Lock()

    async def send_json(self, obj: dict):
        msg = json.dumps(obj, separators=(',', ':')) + '\n'
        async with self._send_lock:
            try:
                self.writer.write(msg.encode())
                await self.writer.drain()
            except (ConnectionResetError, BrokenPipeError, OSError):
                pass  # client disconnected; handled in the read loop

    async def send_set_difficulty(self, diff: float):
        """Send mining.set_difficulty notification.  (SOP Â§16.2)"""
        await self.send_json({
            "id": None,
            "method": "mining.set_difficulty",
            "params": [diff],
        })

    async def send_notify(self, job: Job, clean: bool = False):
        """Send mining.notify.  (SOP Â§12.2)"""
        await self.send_json({
            "id": None,
            "method": "mining.notify",
            "params": [
                job.job_id,
                job.prevhash,
                job.coinb1,
                job.coinb2,
                job.merkle_branches,
                job.bbversion,
                job.nbit,
                job.ntime,
                clean,
            ],
        })

    async def send_version_mask(self, mask: int):
        """Advertise BIP-320 version rolling mask."""
        await self.send_json({
            "id": None,
            "method": "mining.set_version_mask",
            "params": [f"{mask:08x}"],
        })


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# STRATUM SERVER
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class StratumServer:
    def __init__(self, config: Config):
        self.config    = config
        self.rpc       = BitcoinRPC(config.btcd_url, config.btcd_auth, config.btcd_pass)
        self.jobs      = JobManager(config, self.rpc)  # JobManager needs rpc only for logging
        self.validator = ShareValidator(config, self.rpc)

        self.clients: Dict[int, StratumClient] = {}
        self._cid_counter = 0
        self._clients_lock = asyncio.Lock()

        self._running       = False
        self._last_prevhash = ""

    # â”€â”€ helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _next_cid(self) -> int:
        self._cid_counter += 1
        return self._cid_counter

    # â”€â”€ TCP handler â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _handle_client(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter):
        cid    = self._next_cid()
        client = StratumClient(cid, reader, writer, self.config)

        async with self._clients_lock:
            self.clients[cid] = client

        logging.info(f"[{cid}] connected from {client.address}")

        buf = ""
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(reader.read(8192), timeout=600)
                except asyncio.TimeoutError:
                    logging.debug(f"[{cid}] idle timeout")
                    break
                if not chunk:
                    break
                buf += chunk.decode('utf-8', errors='replace')
                while '\n' in buf:
                    line, buf = buf.split('\n', 1)
                    line = line.strip()
                    if line:
                        await self._dispatch(client, line)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logging.debug(f"[{cid}] error: {exc}")
        finally:
            async with self._clients_lock:
                self.clients.pop(cid, None)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            logging.info(f"[{cid}] {client.workername or client.address} disconnected")

    # â”€â”€ message dispatcher â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _dispatch(self, client: StratumClient, line: str):
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            logging.debug(f"[{client.client_id}] bad JSON: {line[:80]}")
            return

        method = msg.get('method', '')
        mid    = msg.get('id')
        params = msg.get('params') or []

        if method == 'mining.subscribe':
            await self._on_subscribe(client, mid, params)
        elif method == 'mining.authorize':
            await self._on_authorize(client, mid, params)
        elif method == 'mining.submit':
            await self._on_submit(client, mid, params)
        elif method == 'mining.extranonce.subscribe':
            await client.send_json({"id": mid, "result": True, "error": None})
        elif method == 'mining.get_transactions':
            await client.send_json({"id": mid, "result": [], "error": None})
        else:
            logging.debug(f"[{client.client_id}] unknown method: {method!r}")

    # â”€â”€ mining.subscribe  (SOP Â§10) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _on_subscribe(self, client: StratumClient, mid, params):
        """
        Assign extranonce1, mark client subscribed, reply, then send
        initial difficulty + notify.  (SOP Â§10.3â€“10.4)
        """
        enonce1_bin      = self.jobs.next_enonce1()
        client.enonce1_bin = enonce1_bin
        client.enonce1_hex = enonce1_bin.hex()
        client.subscribed  = True

        session_hex = f"{client.session_id:08x}"

        await client.send_json({
            "id": mid,
            "result": [
                [["mining.notify", session_hex]],
                client.enonce1_hex,
                self.config.nonce2length,
            ],
            "error": None,
        })

        # Advertise BIP-320 version mask if configured
        if self.config.version_mask:
            await client.send_version_mask(self.config.version_mask)

        # Immediately send initial difficulty and a job  (SOP Â§10.4)
        await client.send_set_difficulty(client.difficulty)
        job = self.jobs.current_job
        if job:
            await client.send_notify(job, clean=False)

        logging.info(
            f"[{client.client_id}] subscribed from {client.address}, "
            f"enonce1={client.enonce1_hex}"
        )

    # â”€â”€ mining.authorize  (SOP Â§11) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _on_authorize(self, client: StratumClient, mid, params):
        """
        Accept all workers in pool mode (password ignored).
        (SOP Â§11.2â€“11.3)
        """
        if not params:
            await client.send_json({"id": mid, "result": False,
                                    "error": "missing params"})
            return

        workername       = params[0] if len(params) > 0 else ""
        password         = params[1] if len(params) > 1 else ""
        client.workername = workername
        client.password   = password
        client.authorized = True

        await client.send_json({"id": mid, "result": True, "error": None})
        logging.info(f"[{client.client_id}] authorized as {workername!r}")

    # â”€â”€ mining.submit  (SOP Â§13) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _on_submit(self, client: StratumClient, mid, params):
        """
        Validate a share submission.  (SOP Â§13.1â€“13.2 + Â§14)
        params: [workername, job_id, nonce2, ntime, nonce, version_mask?]
        """
        if not client.authorized:
            await client.send_json({"id": mid, "result": False,
                                    "error": "unauthorized"})
            return

        if not params or len(params) < 5:
            await client.send_json({"id": mid, "result": False,
                                    "error": "invalid params"})
            return

        workername       = params[0]
        job_id           = params[1]
        nonce2_hex       = params[2]
        ntime_hex        = params[3]
        nonce_hex        = params[4]
        version_mask_hex = params[5] if len(params) > 5 else None

        # Workername mismatch check  (SOP Â§13.2)
        if workername != client.workername:
            await client.send_json({"id": mid, "result": False,
                                    "error": "worker mismatch"})
            return

        # Lookup job  (SOP Â§13.2)
        job = self.jobs.get_job(job_id)
        if not job:
            await client.send_json({"id": mid, "result": False,
                                    "error": "job not found"})
            return

        is_stale = self.jobs.is_stale(job_id)

        # Validate share
        accepted, error, share_diff, is_block = self.validator.validate(
            client, job, nonce2_hex, ntime_hex, nonce_hex, version_mask_hex
        )

        if accepted:
            client.share_times.append(time.monotonic())
            if share_diff > client.best_diff:
                client.best_diff = share_diff

            tag = "BLOCK" if is_block else ("stale_ok" if is_stale else "ok")
            logging.info(
                f"[{client.client_id}] share {tag}: "
                f"job={job_id}, diff={share_diff:.2f}/{client.difficulty}, "
                f"worker={workername}"
            )
            await client.send_json({"id": mid, "result": True, "error": None})
            # Potentially adjust difficulty after each accepted share
            #await self._maybe_adjust_diff(client)

        else:
            logging.info(
                f"[{client.client_id}] share rejected: {error}, worker={workername}"
            )
            await client.send_json({"id": mid, "result": False, "error": error})

    # â”€â”€ difficulty adjustment  (SOP Â§16) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _maybe_adjust_diff(self, client: StratumClient):
        """
        VDIFF algorithm: target 0.3 shares/second over the last 5 minutes.
        Adjust only when outside the [0.15, 0.4] sps dead-band.
        (SOP Â§16.1)
        """
        now    = time.monotonic()
        cutoff = now - 300.0  # 5 minutes
        client.share_times = [t for t in client.share_times if t > cutoff]
        n = len(client.share_times)
        if n < 8:
            return
        elapsed = now - client.share_times[0]
        if elapsed < 1.0:
            return

        sps = n / elapsed
        drr = sps / client.difficulty

        if 0.15 < drr < 0.4:
            return  # already in target band

        optimal = max(1, int(sps * 3.33))     # target 0.3 sps
        optimal = max(optimal, self.config.mindiff)
        if self.config.maxdiff > 0:
            optimal = min(optimal, self.config.maxdiff)

        cur = client.difficulty
        if   optimal > cur * 1.5:   optimal = cur * 2
        elif optimal < cur * 0.5:   optimal = cur // 2
        optimal = max(optimal, self.config.mindiff)

        if optimal != cur:
            client.difficulty = optimal
            logging.info(
                f"[{client.client_id}] diff adj {cur} â†’ {optimal} "
                f"(sps={sps:.3f})"
            )
            await client.send_set_difficulty(optimal)

    # â”€â”€ broadcast â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def broadcast_job(self, job: Job, clean: bool = False):
        """Push a new job to every subscribed client.  (SOP Â§12.1)"""
        async with self._clients_lock:
            clients = list(self.clients.values())

        for c in clients:
            if c.subscribed:
                try:
                    await c.send_notify(job, clean=clean)
                except Exception as exc:
                    logging.debug(f"[{c.client_id}] broadcast error: {exc}")

    # â”€â”€ GBT poller â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _poll_gbt(self):
        """
        Background task: poll bitcoind every blockpoll ms.
        Sends a clean job on a new block; periodic forced updates every
        update_interval seconds.  (SOP Â§3, Â§5.2, Â§12.1)
        """
        interval         = self.config.blockpoll / 1000.0
        force_interval   = self.config.update_interval
        last_force_time  = time.monotonic()
        loop             = asyncio.get_event_loop()

        while self._running:
            try:
                gbt = await loop.run_in_executor(None, self.rpc.getblocktemplate)
                if gbt:
                    new_prevhash = gbt.get('previousblockhash', '')
                    now          = time.monotonic()

                    clean        = (new_prevhash != self._last_prevhash)
                    force_update = (now - last_force_time) >= force_interval

                    if clean:
                        self._last_prevhash = new_prevhash
                        logging.info(f"New block! prevhash=â€¦{new_prevhash[-8:]}")

                    if clean or force_update:
                        if force_update:
                            last_force_time = now
                        job = self.jobs.new_job_from_gbt(gbt, clean=clean)
                        if job:
                            await self.broadcast_job(job, clean=clean)

            except Exception as exc:
                logging.error(f"GBT poll error: {exc}")

            await asyncio.sleep(interval)

    # â”€â”€ startup â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def start(self) -> List[asyncio.AbstractServer]:
        """
        Connect to bitcoind, build the first job, start TCP listener(s)
        and the GBT poller.  Returns the list of asyncio server objects.
        """
        self._running = True
        loop          = asyncio.get_event_loop()

        # Initial GBT  (SOP Â§5)
        logging.info(f"Connecting to bitcoind at {self.config.btcd_url}â€¦")
        try:
            gbt = await loop.run_in_executor(None, self.rpc.getblocktemplate)
            if gbt:
                self._last_prevhash = gbt.get('previousblockhash', '')
                job = self.jobs.new_job_from_gbt(gbt, clean=True)
                if job:
                    logging.info(f"Initial job: {job.job_id} (height {job.height})")
        except Exception as exc:
            logging.error(f"Could not fetch initial GBT: {exc}")
            logging.warning("Will keep retrying in poll loopâ€¦")

        # Start GBT polling task
        asyncio.create_task(self._poll_gbt())

        # Start TCP server(s)
        servers: List[asyncio.AbstractServer] = []
        for addr in self.config.serverurl:
            host, port_str = addr.rsplit(':', 1)
            port = int(port_str)
            srv  = await asyncio.start_server(self._handle_client, host, port)
            servers.append(srv)
            logging.info(f"Stratum listening on {host}:{port}")

        return servers


# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# MAIN
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def setup_logging(logdir: str):
    os.makedirs(logdir, exist_ok=True)
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    sh = logging.StreamHandler()
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    fh = logging.FileHandler(os.path.join(logdir, 'stratum.log'))
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    root.addHandler(fh)


def _write_example_config(path: str):
    example = {
        "btcd": [{"url": "127.0.0.1:8538", "auth": "rpcuser", "pass": "rpcpassword"}],
        "btcaddress":      "YOUR_TITCOIN_WALLET_ADDRESS",
        "btcsig":          "/DIY EleKtronics/",
        "nonce1length":    4,
        "nonce2length":    8,
        "serverurl":       ["127.0.0.1:3334"],
        "mindiff":         1,
        "startdiff":       512,
        "maxdiff":         0,
        "update_interval": 30,
        "blockpoll":       100,
        "version_mask":    "1fffe000",
        "logdir":          "logs",
    }
    with open(path, 'w') as fh:
        json.dump(example, fh, indent=2)
    print(f"Created example config at {path!r}. Edit it and restart.")


async def main():
    config_path = sys.argv[1] if len(sys.argv) > 1 else 'pool.conf'

    if not os.path.exists(config_path):
        _write_example_config(config_path)
        return

    config = Config.from_file(config_path)
    setup_logging(config.logdir)

    if not config.btcaddress or config.btcaddress == "YOUR_TITCOIN_WALLET_ADDRESS":
        print("ERROR: set btcaddress in pool.conf before starting.")
        sys.exit(1)

    logging.info("=" * 60)
    logging.info("  Stratum Mining Pool Server")
    logging.info(f"  Pool address : {config.btcaddress}")
    logging.info(f"  nonce1length : {config.nonce1length}")
    logging.info(f"  nonce2length : {config.nonce2length}")
    logging.info(f"  startdiff    : {config.startdiff}")
    logging.info("=" * 60)

    server = StratumServer(config)
    servers = await server.start()

    try:
        await asyncio.gather(*[s.serve_forever() for s in servers])
    except (KeyboardInterrupt, asyncio.CancelledError):
        logging.info("Shutting downâ€¦")
    finally:
        server._running = False
        for s in servers:
            s.close()


if __name__ == '__main__':
    asyncio.run(main())


