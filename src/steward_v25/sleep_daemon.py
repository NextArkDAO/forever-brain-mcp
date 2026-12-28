"""One sleep cycle on an explicit staging projection. The default rehearsal is in memory."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import fcntl
import json
import os
import re
import sys

if __name__ == "__main__" and not __package__:
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "steward_v25"

from .adapters import _utc, normalize, validate
from .gemma import DEFAULT, Gemma, checked
from .myelin_distiller import _stage_drafts
from .safety import require_clean
from .storage import LIMIT, decode, encode, publish, read, require_private, sha, staged

RINGS = ("crew", "private")
FORMAT = "steward-v2/1"
PROTECTED = ("identity", "principle", "decision", "preference")


def _time(stamp):
    return datetime.fromisoformat(_utc(stamp).replace("Z", "+00:00"))


def _stamp(dt):
    return dt.isoformat().replace("+00:00", "Z")


def _access(scope, owner):
    if scope not in RINGS or (scope == "private" and owner is not True):
        raise ValueError("private scope requires an independent owner gate")


def make_vault(records):
    """Project already attributed records into independent ring-local namespaces."""
    state = {ring: {"nextRun": 1, "cold": [], "hot": []} for ring in RINGS}
    state.update(format=FORMAT, authority={})
    records = list(records)
    for row in records:
        validate(row)
    for ring in RINGS:
        selected = [r for r in records if r["ring"] == ring]
        last = max((r.get("id", 0) for r in selected), default=0)
        for row in selected:
            if "id" not in row:
                last += 1
                row = dict(row, id=last)
            state[ring]["hot"].append(row)
    return _load(encode(state))


def _rows(part):
    return part["hot"] + [r for cp in part["cold"] for r in cp["archived"]]


def _lessons(part):
    return [r for cp in part["cold"] for r in cp["lessons"]]


def _check_lessons(cp, ring):
    """Bind every stored principle to a matching multiset of archived episodes."""
    fields = {"id", "topic", "ring", "supersedes", "trust_label", "event_at", "recorded_at",
              "evidence", "principle", "method"}
    groups = defaultdict(list)
    for row in cp["archived"]:
        if not _eligible(row):
            raise ValueError("ineligible archive entry")
        groups[_cluster(row)].append(row)
    repeated = [group for _, group in sorted(groups.items()) if len(group) > 1]
    if len(repeated) != len(cp["lessons"]):
        raise ValueError("lessons disagree with archive")
    max_row = max((r["id"] for r in cp["archived"]), default=0)
    for lesson, group in zip(cp["lessons"], repeated):
        if type(lesson) is not dict or set(lesson) not in (fields, fields | {"workflow"}):
            raise ValueError("unexpected lesson")
        group.sort(key=lambda r: (_time(r["recorded_at"]), r["id"]))
        parent = group[-1]
        flow = parent["payload"].get("workflow")
        evidence = [{"id": r["id"], "sha256": sha(encode(r))} for r in group]
        if (type(lesson["id"]) is not int or lesson["id"] <= max_row
                or encode(lesson["evidence"]) != encode(evidence)
                or lesson["supersedes"] != parent["id"]
                or lesson["topic"] != parent["topic"]
                or lesson["event_at"] != _stamp(max(_time(r["event_at"]) for r in group))
                or lesson["method"] not in ("heuristic", "gemma")
                or (ring == "crew" and lesson["method"] != "heuristic")
                or type(lesson["principle"]) is not str or not 1 <= len(lesson["principle"]) <= 240):
            raise ValueError("lesson evidence mismatch")
        if lesson["method"] == "gemma":
            checked(lesson["principle"])
        elif lesson["principle"] != _heuristic(group, ring):
            raise ValueError("heuristic text disagrees with archive")
        if (_verified(group, flow, ring) != ("workflow" in lesson)
                or ("workflow" in lesson and encode(lesson["workflow"]) != encode(flow))):
            raise ValueError("unsupported workflow evidence")
        max_row = lesson["id"]


def _load(raw):
    obj = decode(raw)
    if (type(obj) is not dict or set(obj) != {"format", "authority", *RINGS}
            or obj["format"] != FORMAT or type(obj["authority"]) is not dict):
        raise ValueError("expected a staged v2 projection")
    require_clean(obj["authority"])
    for ring in RINGS:
        part = obj[ring]
        if (not isinstance(part, dict) or set(part) != {"hot", "cold", "nextRun"}
                or type(part["hot"]) is not list or type(part["cold"]) is not list
                or type(part["nextRun"]) is not int or part["nextRun"] != len(part["cold"]) + 1):
            raise ValueError("invalid checkpoint stack")
        for number, cp in enumerate(reversed(part["cold"]), 1):
            if (type(cp) is not dict or set(cp) != {"runId", "before", "plan_hash", "archived", "lessons"}
                    or type(cp["runId"]) is not int or cp["runId"] != number
                    or type(cp["archived"]) is not list or type(cp["lessons"]) is not list
                    or not all(re.fullmatch("[0-9a-f]{64}", cp[k]) for k in ("before", "plan_hash"))):
                raise ValueError("bad checkpoint")
        rows = _rows(part)
        index = {}
        for row in rows:
            validate(row)
            if row["ring"] != ring or "id" not in row:
                raise ValueError("record in wrong store or missing id")
            if encode(index.setdefault(row["id"], row)) != encode(row):
                raise ValueError("conflicting revision id")
        for checkpoint in part["cold"]:
            _check_lessons(checkpoint, ring)
        for lesson in reversed(_lessons(part)):
            require_clean(lesson)
            if (lesson["ring"] != ring or type(lesson["id"]) is not int or lesson["id"] in index
                    or type(lesson["supersedes"]) is not int
                    or not 0 < lesson["supersedes"] < lesson["id"]
                    or lesson["trust_label"] != ("untrusted" if ring == "crew" else "advisory")
                    or (ring == "crew" and "workflow" in lesson)):
                raise ValueError("invalid advisory lineage")
            _time(lesson["event_at"])
            _time(lesson["recorded_at"])
            index[lesson["id"]] = lesson
        for row in index.values():
            if "supersedes" in row:
                parent = index.get(row["supersedes"])
                if (not parent or parent["topic"] != row["topic"]
                        or _time(parent["recorded_at"]) > _time(row["recorded_at"])):
                    raise ValueError("missing, unrelated or later parent")
    return obj


def _eligible(row):
    body = row.get("payload", {})
    protected = (str(body.get("kind", "")).strip().lower() in PROTECTED or
                 row.get("topic", "").strip().lower().split(".")[0] in PROTECTED or
                 str(body.get("status", "")).strip().lower() in ("current", "active") or body.get("pinned") is True)
    return row.get("aged") is True and not row.get("pinned") and not protected


def steward_apply(state):
    """Stable Lean partition. Effective pins also cover protected episode metadata."""
    kept, archived = [], []
    for entry in state["hot"]:
        (archived if _eligible(entry) else kept).append(entry)
    checkpoint = {"runId": state["nextRun"], "archived": archived}
    return {"hot": kept, "cold": [checkpoint, *state["cold"]], "nextRun": state["nextRun"] + 1}


def steward_undo(state):
    """Restore the latest partition and preserve multiplicities, including duplicates."""
    if not state["cold"]:
        return state
    head, *tail = state["cold"]
    return {"hot": state["hot"] + head["archived"], "cold": tail,
            "nextRun": max(0, state["nextRun"] - 1)}


def _excerpt(row):
    return " ".join(row["payload"].get("text", "").split())[:160]


def _cluster(row):
    flow = row["payload"].get("workflow")
    if flow is not None:
        return row["topic"], "workflow", sha(encode(flow))
    text = re.sub(r"\b\d+\b", "#", _excerpt(row).casefold())
    return row["topic"], "observation", text or sha(encode(row["payload"]))


def _verified(group, flow, scope):
    return (flow is not None and flow["verified"] is True and scope == "private"
            and len({r["id"] for r in group}) >= 2
            and len({_time(r["event_at"]) for r in group}) >= 2)


def _heuristic(group, scope):
    parent = group[-1]
    topic = parent["topic"]
    flow = parent["payload"].get("workflow")
    excerpts = [_excerpt(r) for r in group[-3:]]
    if _verified(group, flow, scope):
        rule = "Repeat the verified sequence for " + topic + " and require every check to pass."
    elif flow:
        rule = "Collect independent verification for " + topic + " before reusing this workflow."
    elif excerpts[-1]:
        # Keep statements descriptive. Generalize varying run numbers and
        # never turn repeated external assertions into owner instructions.
        observation = excerpts[-1] if len(set(excerpts)) == 1 else re.sub(
            r"\b\d+\b", "[number]", excerpts[-1])
        rule = f"{topic} has {len(group)} matching observations of “{observation}”."
    else:
        rule = "For " + topic + ", review repeated matching results together."
    return rule[:240].rstrip()


def _derive(part, rows, scope, at, model, cached):
    history = _rows(part) + _lessons(part)
    clock = max([at] + [_time(r["recorded_at"]) for r in history])
    next_id = max((r["id"] for r in history), default=0) + 1
    groups = defaultdict(list)
    for row in rows:
        groups[_cluster(row)].append(row)
    lessons, suggestions = [], {}
    for key, group in sorted(groups.items()):
        if len(group) < 2:
            continue
        group.sort(key=lambda r: (_time(r["recorded_at"]), r["id"]))
        topic = key[0]
        parent = group[-1]
        excerpts = [_excerpt(r) for r in group[-3:]]
        flow = parent["payload"].get("workflow")
        verified = _verified(group, flow, scope)
        evidence = [{"id": r["id"], "sha256": sha(encode(r))} for r in group]
        ref = sha(encode(evidence))
        suggestion = None
        if scope == "private":
            suggestion = model.suggest(topic, excerpts) if model else cached.get(ref)
        if suggestion is not None:
            suggestions[ref] = checked(suggestion)
        item = {"id": next_id, "topic": topic, "ring": scope, "supersedes": parent["id"],
                "trust_label": "advisory" if scope == "private" else "untrusted",
                "event_at": _stamp(max(_time(r["event_at"]) for r in group)),
                "recorded_at": _stamp(clock), "evidence": evidence,
                "principle": suggestion or _heuristic(group, scope),
                "method": "gemma" if suggestion else "heuristic"}
        if verified:
            item["workflow"] = flow
        require_clean(item)
        lessons.append(item)
        next_id += 1
    return lessons, suggestions


def _counts(rows):
    return Counter(encode(row) for row in rows)


def _digest(rows):
    return sha(b"".join(sorted(map(encode, rows))))


def _plan(raw, scope, at, *, model=None, cached=None):
    part = _load(raw)[scope]
    selected = [i for i, r in enumerate(part["hot"]) if _eligible(r)]
    moved = [part["hot"][i] for i in selected]
    lessons, suggestions = _derive(part, moved, scope, at, model, cached or {})
    plan = {"mode": "steward_preview", "scope": scope, "reference_time": _stamp(at),
            "runId": part["nextRun"], "before": sha(raw),
            "hot_records_inspected": len(part["hot"]), "candidate_count": len(moved),
            "protected_hot_records": len(part["hot"]) - len(moved),
            "cold_archive_existing": len(_rows(part)) - len(part["hot"]),
            "destructive_deletion": False, "content_sha256": _digest(_rows(part)),
            "candidates": [{"index": i, "id": r["id"], "sha256": sha(encode(r))}
                           for i, r in zip(selected, moved)],
            "lessons": lessons, "advisories": suggestions}
    plan["plan_hash"] = sha(encode(plan))
    if len(encode(plan)) > LIMIT:
        raise ValueError("preview exceeds replay size limit")
    return plan


def _vault(path):
    path = staged(path)
    if not path.name.endswith(".steward.json"):
        raise ValueError("use a dedicated *.steward.json staging file")
    return path


def _authorize_preview(scope, owner, model):
    _access(scope, owner)
    if model is not None and scope != "private":
        raise ValueError("crew data stays offline")


def preview_bytes(raw, *, scope="crew", owner=False, at=None, model=None):
    """Read a bounded in-memory staging projection, with the same gates as a file."""
    _authorize_preview(scope, owner, model)
    if type(raw) is not bytes or len(raw) > LIMIT:
        raise ValueError("expected a bounded byte projection")
    clock = _time(at) if at is not None else datetime.now(timezone.utc).replace(microsecond=0)
    return _plan(raw, scope, clock, model=model)


def preview(path, *, scope="crew", owner=False, at=None, model=None):
    _authorize_preview(scope, owner, model)
    return preview_bytes(read(_vault(path)), scope=scope, owner=owner, at=at, model=model)


def verify_plan(raw, plan, scope, owner):
    _access(scope, owner)
    if (type(plan) is not dict or plan.get("scope") != scope
            or type(plan.get("advisories")) is not dict):
        raise ValueError("plan scoped to a different store")
    expected = _plan(raw, scope, _time(plan["reference_time"]), cached=plan["advisories"])
    if encode(plan) != encode(expected):
        raise ValueError("stale or altered preview")
    return expected


def _transition(raw, plan, scope, owner):
    plan = verify_plan(raw, plan, scope, owner)
    state = _load(raw)
    part = state[scope]
    before = _counts(_rows(part))
    applied = steward_apply(part)
    applied["cold"][0].update(before=sha(raw), plan_hash=plan["plan_hash"], lessons=plan["lessons"])
    restored = steward_undo(applied)
    if (restored["nextRun"] != part["nextRun"] or restored["cold"] != part["cold"]
            or _counts(restored["hot"]) != _counts(part["hot"])):
        raise ValueError("checkpoint roundtrip failed")
    state[scope] = applied
    result = encode(state)
    if len(result) > LIMIT:
        raise ValueError("checkpoint exceeds staging size limit")
    after = _rows(_load(result)[scope])
    if before != _counts(after) or _digest(after) != plan["content_sha256"]:
        raise ValueError("record conservation failed")
    return result


def change(path, plan, *, scope="crew", owner=False, undo=False):
    """Recompute the entire transition. Undo refuses *any* intervening edit."""
    _access(scope, owner)
    path = _vault(path)
    require_private(path.parent)
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = read(path)
        if (not path.stat().st_mode & 0o222
                or not re.fullmatch("[a-f0-9]{64}", plan["before"])):
            raise ValueError("stale, read-only or invalid snapshot")
        backup = path.with_name(".before-" + plan["before"])
        if backup.exists():
            require_private(staged(backup))
        raw = read(backup) if undo else current
        applied = _transition(raw, plan, scope, owner)
        if undo:
            if applied != current:
                raise ValueError("unexpected applied state, undo refused")
            target = raw
        else:
            if backup.exists():
                if read(backup) != raw:
                    raise ValueError("conflicting snapshot")
            else:
                publish(backup, raw)
            target = applied
        publish(path, target, prior=current)
        digest = sha(read(path))
        if digest != (plan["before"] if undo else sha(applied)):
            raise ValueError("persisted digest mismatch")
        part = _load(target)[scope]
        return {"mode": "steward_undo" if undo else "steward_apply", "scope": scope,
                "runId": plan["runId"], "file_sha256": digest, "content_sha256": _digest(_rows(part)),
                "records": len(_rows(part)), "hot": len(part["hot"]), "nextRun": part["nextRun"]}
    finally:
        os.close(folder)


def distill(vault, plan, stage, *, owner=False):
    """Re-derive trusted steps from a matching preview or its exact application."""
    if owner is not True or type(plan) is not dict or plan.get("scope") != "private":
        raise ValueError("private owner review required")
    path = _vault(vault)
    root = staged(stage)
    if root.name != "awaiting_review" or not root.parent.is_dir():
        raise ValueError("select an awaiting_review directory")
    raw = read(path)
    if not re.fullmatch("[a-f0-9]{64}", plan["before"]):
        raise ValueError("bad before digest")
    if sha(raw) != plan["before"]:
        backup = staged(path.with_name(".before-" + plan["before"]))
        require_private(backup)
        before = read(backup)
        if _transition(before, plan, "private", owner) != raw:
            raise ValueError("stale checkpoint")
        raw = before
    verified = verify_plan(raw, plan, "private", owner)
    return _stage_drafts(root, verified["lessons"])


REHEARSAL_TIME = "2026-12-13T03:30:00-05:00"


def fixture():
    """A private and shared rehearsal with overlapping IDs and duplicate evidence."""
    records = []
    for private in (True, False):
        for i, source in enumerate(("lucy", "frost", "sable", "merlin"), 1):
            data = {"text": f"Rehearsal {i} completed"}
            if private:
                data["workflow"] = {"verified": True, "commands": [
                    "python3 -B -m unittest discover -s tests -v"],
                    "checks": ["shasum -a 256 -c SHA256SUMS.txt"]}
            records.append(normalize(source, {
                "id": i, "topic": "package-check", "payload": data,
                "event_at": f"2026-12-10T01:0{5-i}:00Z",
                "recorded_at": f"2026-12-10T02:0{i}:00Z",
                "aged": i != 4, "pinned": i == 3,
            }, private=private))
    state = make_vault([*records, records[0]])
    state["authority"] = {"owner": "private", "visitor": "crew"}
    return (json.dumps(state, indent=2) + "\n").encode()


def configure(parser):
    """Register one-shot sleep actions on a standalone parser or operator subparser."""
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", "--preview", action="store_true",
                        help="preview a projection or rehearse in memory without --vault")
    action.add_argument("--apply", action="store_true", help="checkpoint a verified plan")
    action.add_argument("--undo", action="store_true", help="restore the exact latest preimage")
    action.add_argument("--distill", action="store_true", help="stage reviewed Lucy recipes")
    action.add_argument("--write-fixture", metavar="PATH", help="create a new synthetic *.steward.json")
    parser.add_argument("--vault", metavar="PATH", help="explicit *.steward.json projection")
    parser.add_argument("--scope", choices=RINGS, help="defaults to crew for files")
    parser.add_argument("--owner-approved", action="store_true", help="attest private owner approval")
    parser.add_argument("--plan", metavar="PATH", help="saved dry-run JSON for apply, undo or distill")
    parser.add_argument("--stage", metavar="PATH", help="owner-only awaiting_review/ for distill")
    parser.add_argument("--at", help="preview time in ISO 8601 with seconds and offset")
    parser.add_argument("--gemma", action="store_true", help="opt into a local private preview")
    parser.add_argument("--endpoint", help="numeric loopback llama-server URL")
    parser.add_argument("--timeout", type=float, help="seconds per attempt, default 3, maximum 30")
    parser.add_argument("--retries", type=int, help="extra attempts on transient failure, default 1, maximum 3")


def run(args):
    """Run one job. Model input requires explicit selection of a private file."""
    model_options = (args.endpoint, args.timeout, args.retries)
    if args.write_fixture is not None:
        if (args.gemma or args.owner_approved or any(a is not None for a in
                (*model_options, args.vault, args.plan, args.scope, args.stage, args.at))):
            raise ValueError("fixture creation must be a separate operation")
        data = fixture()
        publish(_vault(args.write_fixture), data)
        return {"mode": "synthetic_fixture", "sha256": sha(data)}
    if args.dry_run == (args.plan is not None) or args.distill != (args.stage is not None):
        raise ValueError("missing or unexpected plan or staging directory")
    if not args.gemma and any(v is not None for v in model_options):
        raise ValueError("sidecar settings require explicit inference")
    if not args.dry_run and (args.gemma or args.at is not None):
        raise ValueError("model and clock options only apply to previews")
    if args.vault is None:
        if not args.dry_run or args.gemma:
            raise ValueError("select an explicit staged projection")
        return _plan(fixture(), args.scope or "private", _time(
            REHEARSAL_TIME if args.at is None else args.at))
    scope = args.scope or "crew"
    _access(scope, args.owner_approved)
    if args.dry_run:
        model = None
        if args.gemma:
            model = Gemma(DEFAULT if args.endpoint is None else args.endpoint,
                          timeout=3.0 if args.timeout is None else args.timeout,
                          retries=1 if args.retries is None else args.retries)
        return preview(args.vault, scope=scope, owner=args.owner_approved, at=args.at, model=model)
    plan = decode(read(args.plan))
    if args.distill:
        if scope != "private":
            raise ValueError("private scope required")
        drafts = distill(args.vault, plan, args.stage, owner=args.owner_approved)
        return {"awaiting_review": drafts}
    return change(args.vault, plan, scope=scope, owner=args.owner_approved, undo=args.undo)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    configure(parser)
    try:
        print(json.dumps(run(parser.parse_args()), ensure_ascii=True, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, OverflowError, RecursionError, AttributeError):
        print("Refused. Check the staging path, scope, owner gate, plan and model settings.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
