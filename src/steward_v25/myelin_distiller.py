"""Render Lucy SKILL.md candidates. Never run the commands."""
import re

from .safety import require_clean
from .storage import encode, publish, require_private, sha, staged

# Exact offline recipes. Adding a verb is an operator-reviewed code change.
RECIPES = frozenset({
    "python3 -V", "python3 -B -m unittest discover -s tests -v",
    "python3 -B -m unittest discover -s tests", "python3 -B -m unittest",
    "python3 -B leak_scan.py .", "python3 -B verification/leak_scan.py", "python3 -B verification/leak_scan.py .",
    "shasum -a 256 -c SHA256SUMS.txt", "git diff --check",
    "git status --short", "git diff --stat", "git diff --cached --check",
})
MAX_TOKENS = 600


def estimate(markdown):
    """Conservative token upper bound for a byte-fallback tokenizer on ASCII."""
    return len(markdown.encode("ascii"))


def _render(lesson):
    require_clean(lesson)
    flow = lesson.get("workflow")
    if (lesson["ring"] != "private" or lesson["trust_label"] != "advisory"
            or not flow or flow["verified"] is not True
            or len({r["id"] for r in lesson["evidence"]}) < 2):
        return None
    actions = flow["commands"]
    checks = flow["checks"]
    if not actions or not checks or not all(s in RECIPES for s in actions + checks):
        raise ValueError("unsupported recipe")
    # Data and advisory prose never become instructions.
    topic = lesson["topic"].lower()
    if not re.fullmatch("[a-z][a-z0-9._-]{0,39}", topic):
        topic = "local-check"
    name = "lucy-" + re.sub("[._-]+", "-", topic).rstrip("-") + "-" + sha(encode(flow))[:10]
    lines = ["---", "name: " + name,
             'description: "Recheck ' + topic + ' in a reviewed local checkout."',
             "---", "", "# Lucy review draft", "",
             "Awaiting operator review. Use only in the approved offline checkout.",
             "Stop at the first nonzero exit. Keep diagnostics local.", "",
             "## Steps", "", "~~~sh", *actions, "~~~", "",
             "## Verification", "", "~~~sh", *checks, "~~~", "",
             "Require exit status 0 from every check. Report pass or the failing step only.", ""]
    draft = "\n".join(lines)
    if estimate(draft) > MAX_TOKENS:
        raise ValueError("recipe exceeds budget")
    return name, draft


def _stage_drafts(root, lessons):
    """Publish checked private recipes without executing or installing them."""
    drafts = {}
    for lesson in lessons:
        candidate = _render(lesson)
        if candidate:
            name, draft = candidate
            if name in drafts:
                raise ValueError("ambiguous draft name")
            drafts[name] = draft
    if not drafts:
        return []
    root.mkdir(mode=0o700, exist_ok=True)
    require_private(root)
    results = []
    for name, draft in sorted(drafts.items()):
        folder = staged(root / name)
        folder.mkdir(mode=0o700, exist_ok=True)
        dest = staged(folder / "SKILL.md")
        require_private(folder)
        if dest.exists():
            raise ValueError("existing or exposed draft refused")
        results.append((dest, draft))
    for dest, draft in results:
        publish(dest, draft.encode())
    return [{"name": dest.parent.name, "chars": len(draft), "token_upper_bound": estimate(draft),
             "sha256": sha(draft.encode())} for dest, draft in results]
