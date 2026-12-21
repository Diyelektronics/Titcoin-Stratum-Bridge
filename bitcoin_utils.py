"""
bitcoin_utils.py — Low-level Bitcoin utilities for the Stratum pool server.

Implements all endianness conversions, hashing primitives, address decoding,
and serialization helpers described in the SOP sections 6, 7.3, and appendices.
"""

import hashlib
import struct


# ─────────────────────────────────────────────────────────────────────────────
# ENDIANNESS CONVERSIONS  (SOP §6)
# ─────────────────────────────────────────────────────────────────────────────

def swap_256(data: bytes) -> bytes:
    """
    Word-swap: reverse the order of 8 × 32-bit words WITHOUT touching bytes
    inside each word.  (SOP §6.1 — used for previousblockhash → Stratum prevhash)

    GBT gives the hash in "display" (human-readable) big-endian; Stratum needs
    the words in reversed order so miners can copy the field verbatim.
    """
    assert len(data) == 32
    words = [data[i * 4:(i + 1) * 4] for i in range(8)]
    return b''.join(reversed(words))


def bswap_256(data: bytes) -> bytes:
    """
    Full 32-byte reversal: byte-swap each 32-bit word AND invert word order.
    (SOP §6.2 — used for txid display → wire format for merkle tree)

    Mathematically equivalent to reversing all 32 bytes.
    Proof: reverse word order → [w7,w6,...,w0]; byte-swap each → full reversal.
    """
    assert len(data) == 32
    return data[::-1]


def flip_32(data: bytes) -> bytes:
    """
    Byte-swap every 32-bit word in 32 bytes (8 words).
    (SOP §6.3 — used before inserting merkle root into the header cache)
    """
    assert len(data) == 32
    result = bytearray(32)
    for i in range(8):
        result[i * 4:(i + 1) * 4] = data[i * 4:(i + 1) * 4][::-1]
    return bytes(result)


def flip_80(data: bytes) -> bytes:
    """
    Byte-swap every 32-bit word in 80 bytes (20 words).
    (SOP §6.3 — converts cached header from display format to wire format
     for SHA-256 input and block submission)
    """
    assert len(data) == 80
    result = bytearray(80)
    for i in range(20):
        result[i * 4:(i + 1) * 4] = data[i * 4:(i + 1) * 4][::-1]
    return bytes(result)


def ser_number(val: int) -> bytes:
    """
    Encode a non-negative 32-bit integer as a Bitcoin script compact integer.
    Returns [length_byte] + [little-endian value bytes].  (SOP §6.5)

    Examples:
        100  (0x64)     → b'\\x01\\x64'
        500  (0x01F4)   → b'\\x02\\xF4\\x01'
        840000 (0xCD0A0) → b'\\x03\\xA0\\xD0\\x0C'
    """
    if val < 0x80:
        length = 1
    elif val < 0x8000:
        length = 2
    elif val < 0x800000:
        length = 3
    else:
        length = 4
    payload = struct.pack('<I', val)[:length]
    return bytes([length]) + payload


def encode_varint(n: int) -> bytes:
    """Bitcoin variable-length integer encoding."""
    if n < 0xfd:
        return struct.pack('B', n)
    elif n <= 0xffff:
        return b'\xfd' + struct.pack('<H', n)
    elif n <= 0xffffffff:
        return b'\xfe' + struct.pack('<I', n)
    else:
        return b'\xff' + struct.pack('<Q', n)


# ─────────────────────────────────────────────────────────────────────────────
# BITCOIN HASHING  (SOP §8.3)
# ─────────────────────────────────────────────────────────────────────────────

def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256d(data: bytes) -> bytes:
    """Double-SHA256 (standard Bitcoin hash)."""
    return sha256(sha256(data))


# Alias matching SOP naming
gen_hash = sha256d


# ─────────────────────────────────────────────────────────────────────────────
# DIFFICULTY  (SOP §14.1 step 5)
# ─────────────────────────────────────────────────────────────────────────────

# Difficulty-1 target for Bitcoin mainnet
DIFF1 = 0x00000000FFFF0000000000000000000000000000000000000000000000000000


def diff_from_hash(hash_bytes: bytes) -> float:
    """
    Calculate share difficulty from a 32-byte block hash (SHA-256 output,
    little-endian).  Higher difficulty = smaller hash.
    """
    h = int.from_bytes(hash_bytes, 'little')
    if h == 0:
        return float('inf')
    return DIFF1 / h


def diff_from_bits(bits_hex: str) -> float:
    """
    Convert compact nBits field (8 hex chars) to difficulty.
    Used to compute network_diff from GBT 'bits'.
    """
    bits = int(bits_hex, 16)
    exp = bits >> 24
    mant = bits & 0x007fffff
    target = mant * (2 ** (8 * (exp - 3)))
    if target == 0:
        return float('inf')
    return DIFF1 / target


# ─────────────────────────────────────────────────────────────────────────────
# BITCOIN ADDRESS → OUTPUT SCRIPT  (SOP §7.3)
# ─────────────────────────────────────────────────────────────────────────────

_B58_ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
_BECH32_CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'


def _decode_base58check(addr: str) -> bytes:
    """Decode Base58Check address; returns 25 raw bytes."""
    n = 0
    for ch in addr:
        idx = _B58_ALPHABET.find(ch)
        if idx < 0:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        n = n * 58 + idx
    raw = n.to_bytes(25, 'big')
    checksum = sha256(sha256(raw[:21]))[:4]
    if raw[21:] != checksum:
        raise ValueError("Base58Check checksum mismatch")
    return raw


def _convertbits(data, frombits: int, tobits: int, pad: bool = True):
    """General bit-level base conversion."""
    acc, bits, ret = 0, 0, []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = ((acc << frombits) | value) & 0xffffffff
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad and bits:
        ret.append((acc << (tobits - bits)) & maxv)
    return ret


def _decode_bech32(address: str) -> bytes:
    """
    Decode any bech32 address (arbitrary HRP) to witness program bytes.
    Supports P2WPKH (20 bytes) and P2WSH (32 bytes).
    """
    addr = address.lower()
    sep = addr.rfind('1')
    if sep < 1:
        raise ValueError("Invalid bech32: no separator")
    data_part = addr[sep + 1:]
    decoded = []
    for ch in data_part:
        v = _BECH32_CHARSET.find(ch)
        if v < 0:
            raise ValueError(f"Invalid bech32 character: {ch!r}")
        decoded.append(v)
    # decoded[0] = witness version, decoded[1:-6] = 5-bit data, [-6:] = checksum
    witness_program = _convertbits(decoded[1:-6], 5, 8, False)
    return bytes(witness_program)


def address_to_script(address: str) -> bytes:
    """
    Convert a Bitcoin address (P2PKH, P2SH, or any bech32/segwit) to its
    scriptPubKey bytes.  (SOP §7.3)
    """
    # ── SegWit / bech32: contains '1' after at least one HRP character ──
    # Heuristic: if it contains a '1' and the part after last '1' looks like
    # bech32 characters, treat it as bech32.
    addr_lower = address.lower()
    sep = addr_lower.rfind('1')
    if sep >= 1 and all(ch in _BECH32_CHARSET for ch in addr_lower[sep + 1:]):
        program = _decode_bech32(address)
        if len(program) == 20:
            return bytes([0x00, 0x14]) + program          # P2WPKH
        elif len(program) == 32:
            return bytes([0x00, 0x20]) + program          # P2WSH
        else:
            raise ValueError(f"Unexpected witness program length: {len(program)}")

    # ── Legacy Base58Check ──
    raw = _decode_base58check(address)
    prefix = raw[0]
    payload = raw[1:21]  # 20-byte hash

    if prefix in (0x00, 0x6f, 0x1c, 0x41):  # P2PKH mainnet / testnet variants
        # OP_DUP OP_HASH160 <20> <hash> OP_EQUALVERIFY OP_CHECKSIG
        return bytes([0x76, 0xa9, 0x14]) + payload + bytes([0x88, 0xac])

    if prefix in (0x05, 0xc4):              # P2SH mainnet / testnet
        # OP_HASH160 <20> <hash> OP_EQUAL
        return bytes([0xa9, 0x14]) + payload + bytes([0x87])

    raise ValueError(f"Unrecognised address version byte: {prefix:#04x}")
