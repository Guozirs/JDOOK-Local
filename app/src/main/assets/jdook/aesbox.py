# -*- coding: utf-8 -*-
"""Pure-Python AES-128-CBC / RSA-OAEP helpers used on Android where Node is unavailable."""

import base64
import hashlib
import os
import urllib.parse

_SBOX = None
_INV_SBOX = None


def _gmul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _init_tables():
    global _SBOX, _INV_SBOX
    if _SBOX is not None:
        return
    sbox = [0] * 256
    for i in range(256):
        inv = 0
        if i != 0:
            for j in range(1, 256):
                if _gmul(i, j) == 1:
                    inv = j
                    break
        s = inv
        for shift in (1, 2, 3, 4):
            rot = ((inv << shift) | (inv >> (8 - shift))) & 0xFF
            s ^= rot
        s ^= 0x63
        sbox[i] = s
    inv_sbox = [0] * 256
    for i, v in enumerate(sbox):
        inv_sbox[v] = i
    _SBOX = sbox
    _INV_SBOX = inv_sbox


def _expand_key(key: bytes):
    _init_tables()
    rcon = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= rcon[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return w


def _add_round_key(state, w, rnd):
    for c in range(4):
        for r in range(4):
            state[r][c] ^= w[rnd * 4 + c][r]


def _encrypt_block(block: bytes, w) -> bytes:
    state = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
    _add_round_key(state, w, 0)
    for rnd in range(1, 11):
        for r in range(4):
            for c in range(4):
                state[r][c] = _SBOX[state[r][c]]
        for r in range(1, 4):
            state[r] = state[r][r:] + state[r][:r]
        if rnd != 10:
            for c in range(4):
                a0, a1, a2, a3 = state[0][c], state[1][c], state[2][c], state[3][c]
                state[0][c] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
                state[1][c] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
                state[2][c] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
                state[3][c] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
        _add_round_key(state, w, rnd)
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[r + 4 * c] = state[r][c]
    return bytes(out)


def _decrypt_block(block: bytes, w) -> bytes:
    state = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
    _add_round_key(state, w, 10)
    for rnd in range(9, -1, -1):
        for r in range(1, 4):
            state[r] = state[r][-r:] + state[r][:-r]
        for r in range(4):
            for c in range(4):
                state[r][c] = _INV_SBOX[state[r][c]]
        _add_round_key(state, w, rnd)
        if rnd != 0:
            for c in range(4):
                a0, a1, a2, a3 = state[0][c], state[1][c], state[2][c], state[3][c]
                state[0][c] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
                state[1][c] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
                state[2][c] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
                state[3][c] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[r + 4 * c] = state[r][c]
    return bytes(out)


def aes_cbc_encrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    _init_tables()
    assert len(key) == 16 and len(iv) == 16
    w = _expand_key(key)
    pad = 16 - (len(data) % 16)
    data = data + bytes([pad]) * pad
    prev = iv
    out = bytearray()
    for i in range(0, len(data), 16):
        chunk = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
        enc = _encrypt_block(chunk, w)
        out.extend(enc)
        prev = enc
    return bytes(out)


def aes_cbc_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    _init_tables()
    assert len(key) == 16 and len(iv) == 16
    if not data or len(data) % 16:
        raise ValueError("bad ciphertext length")
    w = _expand_key(key)
    prev = iv
    out = bytearray()
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        dec = _decrypt_block(block, w)
        out.extend(a ^ b for a, b in zip(dec, prev))
        prev = block
    pad = out[-1]
    if pad < 1 or pad > 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad padding")
    return bytes(out[:-pad])


# ---- api used by patched scripts ----
def aes_box_b64(data: str, key: str, iv: str, decrypt: bool) -> str:
    kb = key.encode("utf-8")[:16]
    ivb = iv.encode("utf-8")[:16]
    if len(kb) != 16 or len(ivb) != 16:
        raise ValueError("key or iv must be 16 bytes")
    if decrypt:
        return aes_cbc_decrypt(base64.b64decode(data), kb, ivb).decode("utf-8")
    return base64.b64encode(aes_cbc_encrypt(data.encode("utf-8"), kb, ivb)).decode("utf-8")


def aes_box_hex_decrypt(data_hex: str, key: str, iv: str) -> str:
    kb = key.encode("utf-8")[:16]
    ivb = iv.encode("utf-8")[:16]
    return aes_cbc_decrypt(bytes.fromhex(data_hex), kb, ivb).decode("utf-8")


def aes_box_hex_encrypt(data: str, key: str, iv: str) -> str:
    kb = key.encode("utf-8")[:16]
    ivb = iv.encode("utf-8")[:16]
    return aes_cbc_encrypt(data.encode("utf-8"), kb, ivb).hex()


# ---- RSA OAEP-SHA256 (zelda) ----
def _b64_der(pem: str) -> bytes:
    lines = [ln.strip() for ln in pem.strip().splitlines() if "-----" not in ln]
    return base64.b64decode("".join(lines))


def _read_tlv(data: bytes, pos: int):
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, data[pos:pos + length], pos + length


def _rsa_key_from_pem(pem: str):
    der = _b64_der(pem)
    tag, spki, _ = _read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError("bad spki")
    tag, _alg, pos = _read_tlv(spki, 0)
    if tag != 0x30:
        raise ValueError("bad alg")
    tag, bitstr, _ = _read_tlv(spki, pos)
    if tag != 0x03:
        raise ValueError("bad bitstring")
    if bitstr[0] != 0:
        raise ValueError("bad bitstring padding")
    tag, rsa, _ = _read_tlv(bitstr[1:], 0)
    if tag != 0x30:
        raise ValueError("bad rsa key")
    tag, nbytes, pos = _read_tlv(rsa, 0)
    if tag != 0x02:
        raise ValueError("bad modulus")
    tag, ebytes, _ = _read_tlv(rsa, pos)
    if tag != 0x02:
        raise ValueError("bad exponent")
    return int.from_bytes(nbytes, "big"), int.from_bytes(ebytes, "big")


def _mgf1(seed: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hashlib.sha256(seed + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:length])


def rsa_oaep_encrypt(message: bytes, n: int, e: int) -> bytes:
    k = (n.bit_length() + 7) // 8
    hlen = 32
    if len(message) > k - 2 * hlen - 2:
        raise ValueError("message too long")
    lhash = hashlib.sha256(b"").digest()
    ps = b"\x00" * (k - len(message) - 2 * hlen - 2)
    db = lhash + ps + b"\x01" + message
    seed = os.urandom(hlen)
    db_mask = _mgf1(seed, k - hlen - 1)
    masked_db = bytes(a ^ b for a, b in zip(db, db_mask))
    seed_mask = _mgf1(masked_db, hlen)
    masked_seed = bytes(a ^ b for a, b in zip(seed, seed_mask))
    em = b"\x00" + masked_seed + masked_db
    m = int.from_bytes(em, "big")
    c = pow(m, e, n)
    return c.to_bytes(k, "big")


_ZELDA_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789^@$#~!*-"


def _encode_uri_component(text: str) -> str:
    return urllib.parse.quote(text, safe="-_.!~*'()")


def zelda(rpk: str, payload: str, stamp: str) -> dict:
    rnd = os.urandom(16)
    key = "".join(_ZELDA_CHARS[b % 70] for b in rnd)
    kb = key.encode("utf-8")

    def aes(text: str) -> str:
        return base64.b64encode(aes_cbc_encrypt(str(text).encode("utf-8"), kb, kb)).decode("ascii")

    raw = "".join(str(rpk or "").split())
    if "BEGIN" in raw:
        pem = rpk
    else:
        import re
        wrapped = re.sub(r"(.{64})", r"\1\n", raw)
        pem = "-----BEGIN PUBLIC KEY-----\n" + wrapped + "\n-----END PUBLIC KEY-----"
    n, e = _rsa_key_from_pem(pem)
    rsa = base64.b64encode(rsa_oaep_encrypt(kb, n, e)).decode("ascii")
    return {
        "charmander": _encode_uri_component(aes(payload)),
        "squirtle": _encode_uri_component(aes(str(stamp))),
        "bulbasaur": _encode_uri_component(rsa),
    }
