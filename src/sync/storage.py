"""Bounded, non-following reads and create-only publication in a local exchange directory."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import stat

from steward_v25.storage import staged

MAX_BYTES = 4 * 1024 * 1024
_VAULT_MARKERS = ("vault.enc.json", "vault.key", "vault.salt", ".vault.lock",
                  "vault.cold.enc.json", "steward.enc.json", "ledger.db", "local.key", "peer.key")


@contextmanager
def _exchange(path, *, writing):
    path = Path(path)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.crew\.json", path.name):
        raise ValueError("expected a .crew.json exchange filename")
    parent = staged(path.parent)
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if writing and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise ValueError("use an owner-only exchange directory")
        for marker in _VAULT_MARKERS:
            try:
                os.stat(marker, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ValueError("refusing a vault directory")
        yield directory, path.name
    finally:
        os.close(directory)


def _distinct(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate field")
    return result


def _no_numbers(value):
    raise ValueError("unexpected number")


def read_document(path):
    with _exchange(path, writing=False) as (directory, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise ValueError("expected a small regular exchange file without links")
            raw = source.read(MAX_BYTES + 1)
            after = os.fstat(fd)
            if (len(raw) != info.st_size or len(raw) > MAX_BYTES or after.st_nlink != 1
                    or after.st_mtime_ns != info.st_mtime_ns or after.st_size != info.st_size):
                raise ValueError("exchange file changed")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_distinct, parse_float=_no_numbers,
                         parse_constant=_no_numbers, parse_int=_no_numbers)
    except (RecursionError, ValueError):
        raise ValueError("invalid exchange JSON") from None
    if type(doc) is not dict:
        raise ValueError("invalid exchange JSON object")
    return doc


def publish(path, data):
    """Sync contents first, then atomically link to the final name without replacing anything."""
    with _exchange(path, writing=True) as (directory, name):
        temporary = ".crew-" + secrets.token_hex(16)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(fd)
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
        finally:
            os.unlink(temporary, dir_fd=directory)
        os.fsync(directory)
