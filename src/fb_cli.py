#!/usr/bin/env python3
"""Forever Brain operator tools. All default rehearsals are local and synthetic."""
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from conformance import differential, lean_fuzzer
import forever_brain_mcp
import steward_v25
from steward_v25 import gemma, sleep_daemon
from sync import crew_sync

ROOT = Path(__file__).resolve().parent


def _manifest(root):
    manifest = root / "SHA256SUMS.txt"
    if manifest.is_symlink():
        raise ValueError("unsafe manifest")
    if not manifest.exists():
        return {"status": "unbundled"}
    checked = set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        path = root / name
        if (name in checked or not name or Path(name).is_absolute() or ".." in Path(name).parts
                or not path.is_file() or path.is_symlink() or root not in path.resolve().parents
                or sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError("release file mismatch")
        checked.add(name)
    if not checked:
        raise ValueError("empty manifest")
    return {"status": "verified", "files": len(checked)}


def doctor():
    """Inspect release resources without importing the server or opening a vault."""
    versions = {}
    for name in ("fastmcp", "cryptography"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    oracle = differential.Oracle()
    return {
        "result": "PASS" if sys.version_info >= (3, 9) and os.name == "posix" else "FAIL",
        "forever_brain": forever_brain_mcp.__version__,
        "memory_steward": steward_v25.__version__,
        "python": platform.python_version(),
        "manifest": _manifest(ROOT),
        "lean_definitions_loaded": len(oracle.functions),
        "mcp_dependencies": versions,
        "mcp_prerequisites_present": sys.version_info >= (3, 11) and all(versions.values()),
        "gemma": {"model": gemma.MODEL, "mode": "opt-in", "probed": False},
        "vault_opened": False,
    }


def _measure(samples, call):
    times = []
    reference = None
    for _ in range(samples):
        start = time.perf_counter_ns()
        value = call()
        times.append((time.perf_counter_ns() - start) / 1e6)
        if reference is None:
            reference = value
        elif reference != value:
            raise ValueError("inconsistent rehearsal")
    return {"median_ms": round(statistics.median(times), 4),
            "p95_ms": round(sorted(times)[math.ceil(.95 * samples)-1], 4)}


def bench(args):
    if not 1 <= args.samples <= 1000:
        raise ValueError("invalid sample count")
    start = time.perf_counter()
    fuzz = lean_fuzzer.run(args.traces, args.seed)
    elapsed = time.perf_counter() - start
    if fuzz["result"] != "PASS":
        return fuzz
    rehearsal = parser().parse_args(["sleep", "--dry-run"])
    return {"result": "PASS", "synthetic": True, "samples": args.samples,
            "sleep_preview": _measure(args.samples, lambda: sleep_daemon.run(rehearsal)),
            "sync_preview": _measure(args.samples, crew_sync.sync_files),
            "conformance": {"traces": fuzz["traces"], "seed": args.seed,
                            "operations": fuzz["operations"], "seconds": round(elapsed, 6),
                            "traces_per_second": round(fuzz["traces"] / max(elapsed, 1e-9), 2),
                            "schedule_sha256": fuzz["schedule_sha256"]}}


def verify_proofs(args):
    kernel = {"status": "not_requested"}
    if args.lean:
        kernel = {"status": "PASS", "axioms": differential.check_kernel(args.lean)}
    result = lean_fuzzer.run(args.traces, args.seed, start=args.start)
    result.update(lean_kernel=kernel, proof_sha256=differential.PINS,
                  oracle="interpreted pinned Lean 4 definitions",
                  definitions=list(differential.DEFINITIONS))
    return result


def _sync(args):
    return crew_sync.sync_files(args.paths, output=args.output, expected_sha256=args.expected_sha256,
                                effective_at=args.effective_at, known_by=args.known_by)


def parser():
    root = argparse.ArgumentParser(prog="fb-cli", description=__doc__, allow_abbrev=False)
    root.add_argument("--version", action="version",
                      version=f"Forever Brain {forever_brain_mcp.__version__} / Steward {steward_v25.__version__}")
    sub = root.add_subparsers(dest="command", required=True)

    def command(name, handler, help_text):
        cmd = sub.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        cmd.set_defaults(handler=handler)
        return cmd

    command("doctor", lambda args: doctor(), "Check local resources, dependency metadata and release hashes.")
    benchmark = command("bench", bench, "Time synthetic conformance, sleep and sync workloads.")
    benchmark.add_argument("--samples", type=int, default=20, help="preview repetitions, 1–1000")
    proofs = command("verify-proofs", verify_proofs, "Verify source pins and compare every generated model step.")
    proofs.add_argument("--lean", type=Path, metavar="BIN", help="also run a trusted local toolchain's bin/lean")
    proofs.add_argument("--start", type=int, default=0, help="zero-based trace index for replay")
    for cmd, n in ((benchmark, 32), (proofs, 1000)):
        cmd.add_argument("--traces", type=int, default=n, help=f"trace count (default {n})")
        cmd.add_argument("--seed", type=int, default=lean_fuzzer.DEFAULT_SEED, help="integer campaign seed")
    sleep_daemon.configure(command("sleep", sleep_daemon.run, "Plan, checkpoint, distill or undo a sleep cycle."))
    sync = command("sync", _sync, "Resolve untrusted crew observations. Omit files for a synthetic preview.")
    action = sync.add_mutually_exclusive_group(required=True)
    action.add_argument("--preview", action="store_true", help="read-only conflict and checksum report")
    action.add_argument("--output", type=Path, help="publish a new *.crew.json snapshot")
    sync.add_argument("--expected-sha256", help="independent preview pin, required for publication")
    sync.add_argument("--effective-at", help="inclusive event cutoff with UTC offset")
    sync.add_argument("--known-by", help="inclusive recording cutoff with UTC offset")
    sync.add_argument("paths", type=Path, nargs="*", help="*.crew.json bundles or snapshots")
    return root


HINTS = {
    "doctor": "Check the manifest and the four pinned proof files in a fresh release directory.",
    "bench": "Check the sample count, trace count and proof sources.",
    "verify-proofs": "Check the pins, integer arguments and any explicit Lean binary.",
    "sleep": "Check staging permissions, scope, owner approval, projection, plan and model settings.",
    "sync": "Check crew envelopes, timestamps, preview pin and fresh output path.",
}


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        report = args.handler(args)
        print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False))
        return 1 if report.get("result") == "FAIL" else 0
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, AttributeError,
            subprocess.SubprocessError) as error:
        # Paths and input values can be private. Do not copy them to error logs.
        print(json.dumps({"result": "REFUSED", "command": args.command,
                          "error": type(error).__name__, "hint": HINTS[args.command]}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
