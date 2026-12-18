"""Checkpoints: a cache of the view state at one log position.

The log is the truth. A checkpoint only saves replay time. A reader sees either a whole
valid file or nothing usable, never half of one: the file is written under a temporary
name, synced, then renamed, and it ends with a checksum of everything before it.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import zlib
from pathlib import Path

from claims_engine.events import Domain
from claims_engine.faults import NO_FAULTS, Faults
from claims_engine.views import Views

_MAGIC = b"CTMCKPT1"
_SUFFIX = ".ckpt"


class CheckpointError(Exception):
    """The file is torn, corrupt, or was written for a different calendar."""


def _header(domain: Domain, applied_seq: int, chain: bytes) -> dict[str, object]:
    return {
        "applied_seq": applied_seq,
        "byteorder": sys.byteorder,
        "chain": chain.hex(),
        "days": domain.days,
        "dtp_cap": domain.dtp_cap,
        "epoch": domain.epoch.isoformat(),
    }


def path_for(directory: Path, applied_seq: int) -> Path:
    return directory / f"{applied_seq:012d}{_SUFFIX}"


def list_seqs(directory: Path) -> list[int]:
    """The log positions that have a checkpoint file, ascending."""
    return sorted(int(p.stem) for p in directory.glob(f"*{_SUFFIX}"))


def write(
    directory: Path, views: Views, applied_seq: int, chain: bytes, faults: Faults = NO_FAULTS
) -> Path:
    """Write one checkpoint atomically. Time and space O(state)."""
    header = json.dumps(_header(views.domain, applied_seq, chain), sort_keys=True).encode()
    body = b"".join(
        [_MAGIC, struct.pack("<I", len(header)), header, zlib.compress(views.serialize(), 1)]
    )
    blob = body + hashlib.sha256(body).digest()
    final = path_for(directory, applied_seq)
    tmp = final.with_suffix(".tmp")
    faults.hit("ckpt.before_write")
    with open(tmp, "wb") as f:
        f.write(blob[: len(blob) // 2])
        faults.hit("ckpt.mid_write")
        f.write(blob[len(blob) // 2 :])
        f.flush()
        os.fsync(f.fileno())
    faults.hit("ckpt.before_rename")
    os.replace(tmp, final)
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    faults.hit("ckpt.after_rename")
    return final


def load(path: Path, domain: Domain) -> tuple[int, bytes, Views]:
    """Read one checkpoint. Returns (applied_seq, chain, views). Raises CheckpointError."""
    blob = path.read_bytes()
    body, checksum = blob[:-32], blob[-32:]
    if len(blob) < len(_MAGIC) + 4 + 32 or hashlib.sha256(body).digest() != checksum:
        raise CheckpointError(f"{path.name}: checksum mismatch")
    if body[: len(_MAGIC)] != _MAGIC:
        raise CheckpointError(f"{path.name}: not a checkpoint")
    start = len(_MAGIC) + 4
    (size,) = struct.unpack_from("<I", body, len(_MAGIC))
    header = json.loads(body[start : start + size])
    applied_seq, chain = int(header["applied_seq"]), bytes.fromhex(header["chain"])
    if header != _header(domain, applied_seq, chain):
        raise CheckpointError(f"{path.name}: written for a different calendar or machine")
    views = Views.deserialize(domain, zlib.decompress(body[start + size :]))
    return applied_seq, chain, views
