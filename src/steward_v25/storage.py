"""Small offline storage boundary for operator-controlled POSIX staging directories."""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import tempfile

LIMIT = 32 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON field")
        return obj

    def invalid(_):
        raise ValueError("non-finite number")

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            invalid(value)
        return number

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=invalid, parse_float=finite)


def staged(path):
    path = Path(path).absolute()
    forbidden = {".hermes", ".forever-brain", ".fbvault", ".openclaw", ".claude", ".gemini", "launchagents", "launchdaemons"}
    if ".." in path.parts or any(p.casefold() in forbidden for p in path.parts):
        raise ValueError("use an isolated staging directory")
    for part in [*reversed(path.parents), path]:
        # macOS exposes the system temporary directories through these aliases.
        if part.is_symlink() and not (str(part) in ("/tmp", "/var") and part.resolve() == Path("/private") / part.name):
            raise ValueError("links refused")
    # Do not let either staging surface write under configured vault roots,
    # even before a first vault write or via macOS's temporary-path aliases.
    for name in ("FOREVER_BRAIN_DIR", "FOREVER_BRAIN_SHARED_DIR"):
        value = os.environ.get(name)
        if value:
            protected = Path(value).expanduser().resolve()
            resolved = path.resolve()
            if protected in (resolved, *resolved.parents):
                raise ValueError("refusing a configured vault directory")
    return path


def read(path):
    path = staged(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > LIMIT:
        raise ValueError("expected a small, single-link regular file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        data = stream.read(LIMIT + 1)
        after = os.fstat(stream.fileno())
        if (len(data) != st.st_size or after.st_nlink != 1 or after.st_mtime_ns != st.st_mtime_ns
                or not os.path.samestat(st, after)):
            raise ValueError("staging file changed")
        return data


def require_private(path):
    info = path.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("expected an owner-only staging location")


def publish(path, data, *, prior=None):
    """Publish a new file exclusively, or replace a verified preimage."""
    path = staged(path)
    require_private(path.parent)
    if len(data) > LIMIT:
        raise ValueError("output too large")
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if prior is None:
            os.link(tmp, path)
        else:
            if not path.stat().st_mode & 0o222 or read(path) != prior:
                raise ValueError("stale or read-only staging file")
            os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(tmp).unlink(missing_ok=True)
    if read(path) != data:
        raise ValueError("post-write verification failed")
