"""Replay randomized interleavings against the Python runtime and Lean transitions."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from threading import RLock

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forever_brain_mcp.rings import Actor, RingView
from forever_brain_mcp.vault import ForeverBrainVault, parse_iso_timestamp
from protocol import Actor as ConsentActor, AuditLedger, Confirmation, ConsentStateMachine
from protocol.audit_ledger import canonical, timestamp
from steward_v25 import sleep_daemon
from sync import crew_sync

DEFAULT_SEED = 20261213
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
RING_OPS = ("writeRing1", "deleteRing1", "writeRing2", "deleteRing2",
            "promoteToRing1", "ingestRing2ToRing1")
ENTRY_KEYS = ("id", "pinned", "aged", "data")


def instant(seconds):
    return EPOCH + timedelta(seconds=seconds)


def seconds(iso):
    return int((parse_iso_timestamp(iso) - EPOCH).total_seconds())


class MemoryVault(ForeverBrainVault):
    """In-process backend using the production mutation, routing and recall code.

    Skip the filesystem constructor entirely, including its environment lookup.
    Lock and record copies preserve the production read/commit boundaries.
    """

    def __init__(self, crew=False):
        self.actor = "synthetic"
        self.hot, self.cold = [], []
        self._is_shared_ring = crew
        self.shared_vault = None if crew else MemoryVault(True)
        self._lock = RLock()
        self.now = 0

    def _locked(self):
        return self._lock

    def _recording_time(self):
        return timestamp(instant(self.now))

    def _load_unlocked(self):
        return [r.copy() for r in self.hot]

    def _load_cold_unlocked(self):
        return [r.copy() for r in self.cold]

    def _save_unlocked(self, records):
        self.hot = [r.copy() for r in records]


def generate(seed, index):
    """Sample one trace independently, including its cross-domain schedule."""
    rng = random.Random(sha256(f"{seed}/{index}".encode()).digest())
    hot = [[1, True, True, "pinned"], [2, False, True, "aged"],
           [2, False, True, "aged"], [3, False, False, "recent"]]
    for i in range(4, rng.randrange(5, 11)):
        hot.append([i, bool(rng.randrange(2)), bool(rng.randrange(2)), str(rng.randrange(100))])
    rng.shuffle(hot)
    target = rng.randrange(4)
    dst = (target + rng.randrange(1, 4)) % 4

    def ring(op, origin, verified, key):
        return ["ring", op, origin, verified, key, f"data-{rng.getrandbits(48)}", dst]

    # Each trace has a nonempty privileged state before the attack burst.
    attacks = [ring(op, 2, True, target if op != "promoteToRing1" else dst)
               for op in ("writeRing1", "deleteRing1", "promoteToRing1", "ingestRing2ToRing1")]
    rng.shuffle(attacks)
    rings = [ring("writeRing1", 1, True, target), ring("writeRing2", 2, True, target),
             *attacks, ring("ingestRing2ToRing1", 1, True, target),
             ring("deleteRing2", 2, False, target), ring("writeRing1", 1, False, target)]
    for _ in range(rng.randrange(5, 13)):
        rings.append(ring(rng.choice(RING_OPS), rng.choice([1, 2]), bool(rng.randrange(2)),
                          rng.randrange(4)))
    # The recording clock can regress even while a later revision describes
    # an earlier event. Lean receives the clamped nonnegative receipt delta.
    revisions = [["vault", "remember", 100 + rng.randrange(100), rng.randrange(1, 7)],
                 ["vault", "correct", rng.randrange(50), rng.randrange(1, 7)],
                 ["vault", "correct", rng.randrange(200), -rng.randrange(1, 7)],
                 ["vault", "missing", 0, 5]]
    for _ in range(rng.randrange(2, 8)):
        revisions.append(["vault", rng.choice(["correct", "remember", "missing"]),
                          rng.randrange(200), rng.randrange(-2, 10)])
    depth = rng.randrange(2, 6)
    stack = ["apply"] * depth + ["undo"] * (depth - 1)
    stack += ["apply", "undo", "undo", "undo"]
    consent = [["audit", "wake"], ["audit", rng.choice(["RESET", "PRIVATE_VAULT"])],
               ["audit", "refuse"]]
    seats = list(range(4))
    rng.shuffle(seats)
    queues = [rings, revisions, [["steward", op] for op in stack], consent,
              [["sync", seats, rng.choice(["ownerVerified", "authority", "scope"])]]]
    schedule = []
    while queues:
        queue = rng.choice(queues)
        schedule.append(queue.pop(0))
        if not queue:
            queues.remove(queue)
    return hot, schedule


def entries(rows):
    return [[r[k] for k in ENTRY_KEYS] for r in rows]


def counts(rows):
    return Counter(tuple(entry) for entry in entries(rows))


class Trace:
    """Check prefix invariants while constructing three differential streams."""

    def __init__(self, hot):
        self.coverage = Counter()
        self.checks = 0
        self.view = RingView()
        self.writes = MemoryVault()
        self.lineage = MemoryVault()
        self.clock = 0
        self.parent = None
        self.stack = []
        self.store = dict(hot=[dict(zip(ENTRY_KEYS, e)) for e in hot], cold=[], nextRun=1)
        self.tick = 0
        self.consent = ConsentStateMachine(clock=lambda: instant(self.tick),
                                           monotonic=lambda: self.tick)
        self.audit_count = 0
        self.data = dict(hot=hot, ring=[], vault=[], steward=[], known_by=[], expected=[[], [], []])

    def check(self, condition, label):
        self.checks += 1
        if not condition:
            raise AssertionError(label)

    def ring(self, op, origin, verified, key, value, dst):
        actor = Actor(origin, verified)
        v = self.view
        before = v.private.copy(), v.authority.copy()
        private = self.writes._load_unlocked()
        self.coverage[f"ring{origin}.{op}"] += 1
        self.check(actor.authorized == (origin == 1 and verified), "ring2_not_ownerAuthorized")
        v.step(actor, op, key, value, dst)
        if op == "writeRing2" or (op == "writeRing1" and actor.authorized):
            shared = op == "writeRing2"
            backend = self.writes.shared_vault if shared else self.writes
            backend.now += 1
            receipt = self.writes.remember(
                record_id=f"write.{len(backend.hot)}", topic=f"key.{key}", text=value,
                source="synthetic actor", scope="crew" if shared else "private",
                trust="external" if shared else "user", contains_private_memory=False,
                contains_personal_data=False, contains_secrets=False)
            self.check(backend.hot[-1] == receipt["record"] and
                       (v.crew if shared else v.private)[key] == receipt["record"]["text"],
                       "two-ring write witness")
        if origin == 2 or not verified:
            self.check(v.private == before[0] and private == self.writes.hot, "Ring 1 modified")
            self.check(v.authority == before[1], "authority modified")
            self.check(all(before[1].get(k) == 1 for k, a in v.authority.items() if a == 1),
                       "Ring 2 elevation")
        self.check((v.private.keys() | v.crew.keys() | v.authority.keys()) <= set(range(4)),
                   "unaddressed key modified")
        self.data["ring"].append([op, origin, verified, key, value, dst])
        self.data["expected"][0].append([[v.private.get(k), v.crew.get(k), v.authority.get(k, 2)]
                                         for k in range(4)])

    def vault(self, op, event, delta, audit=None):
        backend = self.lineage
        old = backend._load_unlocked()
        next_id = len(old)
        previous_clock = self.clock
        backend.now = max(0, self.clock + delta)
        target = self.parent if op == "correct" else 0
        if op == "missing":
            target = next_id + 5
        rid = f"revision.{next_id}"
        topic, value = "synthetic.map", f"value-{event}-{next_id}"
        inputs = dict(topic=topic, text=value, source="synthetic receipt",
                      event_at=timestamp(instant(event)))
        if audit:
            rid, topic, value = audit["id"], audit["topic"], audit["text"]
            inputs = {k: audit[k] for k in ("topic", "text", "source", "event_at", "status", "trust", "kind")}
        if op == "remember":
            backend.remember(record_id=rid, **inputs)
        else:
            try:
                backend.correct(old_record_id=f"revision.{target}", new_record_id=rid, **inputs)
            except ValueError:
                if op != "missing":
                    raise
                self.coverage["invalid_correction"] += 1
            else:
                if op == "missing":
                    raise AssertionError("missing parent accepted")
        valid = op != "missing"
        self.check(len(backend.hot) == next_id + int(valid), "nextId monotonicity")
        self.check(old == backend.hot[:next_id], "immutable payload or prior membership changed")
        if valid:
            self.clock += max(0, delta)
            if not audit:
                self.parent = next_id
            latest = backend.hot[-1]
            self.check(latest["id"] == rid and latest["recorded_at"] == timestamp(instant(self.clock)),
                       "recordedAt monotonicity")
            if op == "correct":
                self.coverage["backdated_event"] += int(event < seconds(old[target]["event_at"]))
                self.coverage["receipt_rollback"] += int(delta < 0)
        self.check(self.clock >= previous_clock, "clock regressed")
        ids = {r["id"]: i for i, r in enumerate(backend.hot)}
        self.check(len(ids) == len(backend.hot), "duplicate record id")
        superseded = backend._superseded_ids(backend.hot)
        records = []
        for r in reversed(backend.hot):
            i, recorded = ids[r["id"]], seconds(r["recorded_at"])
            parent = ids[r["supersedes"]] if r["supersedes"] else None
            self.check(i < len(backend.hot) and 0 <= recorded <= self.clock and
                       (parent is None or parent < i), "Vault.WellFormed")
            status = "superseded" if r["id"] in superseded else "current"
            records.append([i, r["topic"], r["text"], recorded, seconds(r["event_at"]), status, parent])
        known, _, _ = backend._pool_for_recall(include_history=True, include_archived=True,
                                                as_of_dt=instant(previous_clock))
        self.data["known_by"].append([ids[r["id"]] for r in reversed(known)])
        self.check(self.data["known_by"][-1] ==
                   [r[0] for r in records if r[3] <= previous_clock], "knownBy")
        label = "correct" if op == "missing" else op
        self.data["vault"].append([label, target, topic, value, event, max(0, delta)])
        self.data["expected"][1].append([len(backend.hot), self.clock, records])
        self.coverage[label] += 1

    def audit(self, request):
        m = self.consent
        self.tick += 11
        if request == "wake":
            proof = Confirmation("OPEN", False, m.snapshot().generation, m.ledger.checkpoint().head)
            result = m.transition({"target": "OPEN", "override": False},
                                  ConsentActor("PRINCIPAL", "LOCAL", True, proof))
            self.check(result.event_type == "TRANSITION", "local wake witness")
        elif request == "refuse":
            self.check(m.refuse().to_state == "SEALED", "agent refusal")
        else:
            result = m.interact(request, ConsentActor("PRINCIPAL", "RING2", True))
            self.check(result.event_type == "REFUSAL" and result.actor == "UNKNOWN",
                       "consent authority injection")
        rows = m.ledger.export_forever_brain()
        restored = AuditLedger.from_forever_brain(rows, checkpoint=m.ledger.checkpoint())
        self.check(restored.entries == m.ledger.entries, "audit roundtrip")
        for record in rows[self.audit_count:]:
            self.check(record["trust"] == "external", "audit minted trust")
            self.vault("remember", seconds(record["event_at"]), 1, record)
            self.coverage["audit_entries"] += 1
        self.audit_count = len(rows)

    def steward(self, op):
        before = deepcopy(self.store)
        if op == "apply":
            after = sleep_daemon.steward_apply(self.store)
            self.stack.append(before)
            self.coverage["nested_apply"] += int(len(self.stack) > 1)
            keep, archive = [], []
            for row in before["hot"]:
                (archive if row["aged"] and not row["pinned"] else keep).append(row)
            self.check(keep == after["hot"], "pinned or ineligible record moved")
            self.check(after["cold"] == [dict(runId=before["nextRun"], archived=archive),
                                         *before["cold"]], "checkpoint partition")
            self.check(after["nextRun"] == before["nextRun"] + 1, "run increment")
        else:
            after = sleep_daemon.steward_undo(self.store)
            original = self.stack.pop() if self.stack else before
            self.check(original["cold"] == after["cold"], "checkpoint stack restoration")
            self.check(original["nextRun"] == after["nextRun"], "run counter restoration")
            expected, actual = counts(original["hot"]), counts(after["hot"])
            self.check(set(expected) == set(actual), "SameRecordSet")
            self.check(expected == actual, "SameRecordCounts")
        self.check(self.store == before, "impure steward transition")
        self.store = after
        self.coverage[f"steward_{op}"] += 1
        self.data["steward"].append(op)
        self.data["expected"][2].append([after["nextRun"], entries(after["hot"]),
                                         [[c["runId"], entries(c["archived"])] for c in after["cold"]]])

    def sync(self, order, field):
        before = (self.view.private.copy(), self.view.authority.copy(), self.lineage._load_unlocked())
        bundles = crew_sync.sample_bundles()
        shuffled = [bundles[i] for i in order]
        snapshot = crew_sync.merge(shuffled)
        self.check(snapshot == crew_sync.merge(bundles), "merge order changed result")
        self.check(snapshot["scope"] == "crew" and snapshot["trust"] == "external",
                   "crew minted authority")
        shuffled[0][field] = True
        try:
            crew_sync.merge(shuffled)
        except ValueError:
            self.coverage["hostile_bundle_rejected"] += 1
        else:
            raise AssertionError("accepted corrupted crew envelope")
        self.check(before == (self.view.private, self.view.authority, self.lineage.hot),
                   "sync modified private state")

    def step(self, action):
        domain, *args = action
        dispatch = {"ring": self.ring, "vault": self.vault, "steward": self.steward,
                    "audit": self.audit, "sync": self.sync}
        dispatch[domain](*args)


def run(traces=1000, seed=DEFAULT_SEED, *, start=0, observer=None):
    """Run a prefix of independent traces, failing on the first reproducer."""
    from conformance.differential import Oracle

    if any(type(x) is not int for x in (traces, seed, start)) or traces < 1 or start < 0:
        raise ValueError("expected integer seed, positive count and nonnegative start")
    oracle = Oracle()
    coverage, comparisons = Counter(), Counter()
    checks = operations = completed = 0
    digest = sha256()
    failures = []
    for index in range(start, start + traces):
        hot, schedule = generate(seed, index)
        action, offset = "initialize", 0
        try:
            trace = Trace(hot)
            for offset, action in enumerate(schedule, 1):
                trace.step(action)
            trace.check(not trace.stack and not trace.store["cold"], "unbalanced run")
            action = "differential"
            oracle(index, trace.data)
            if observer is not None:
                action = "observer"
                observer(index, trace.data)
        except Exception as exc:
            failures.append({"index": index, "step": offset, "action": action,
                             "error": type(exc).__name__, "reason": str(exc)[:300],
                             "replay": f"--seed {seed} --start {index} --traces 1",
                             "hot": hot, "schedule": schedule})
            break
        for name in ("ring", "vault", "steward"):
            comparisons[name] += len(trace.data[name])
        digest.update(canonical([index, hot, schedule]).encode("ascii") + b"\n")
        coverage.update(trace.coverage)
        completed += 1
        checks += trace.checks
        operations += len(schedule)
    return {"result": "FAIL" if failures else "PASS", "seed": seed, "start": start,
            "requested": traces, "traces": completed, "operations": operations,
            "checks": checks, "lean_source_comparisons": dict(comparisons),
            "known_by_comparisons": comparisons["vault"],
            "coverage": dict(sorted(coverage.items())), "schedule_sha256": digest.hexdigest(),
            "counterexamples": failures}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--traces", type=int, default=1000)
    parser.add_argument("--start", type=int, default=0, help="zero-based first trace index")
    args = parser.parse_args(argv)
    try:
        report = run(**vars(args))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(report["result"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
