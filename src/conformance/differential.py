"""Evaluate a closed fragment of Lean 4 directly from the three pinned source files.

This interpreter implements only the expression forms used by the executable
definitions below. The theorem proofs are left to the optional Lean kernel.
There is no eval, generated Python, command execution or user-provided code.
"""
from __future__ import annotations

import hashlib
import operator
from pathlib import Path
import re
import subprocess
import tempfile

PROOFS = Path(__file__).resolve().parents[1] / "formal-proofs"
PINS = {
    "BitemporalLineage.lean": "a705482cc0b691912a3f46b21118b082d4bf964f249b688d78c96b0dae27ae33",
    "StewardReversibility.lean": "c86624220d170a54bb47d61d245ea866c97cba3eedd4fa85b1bf686f21190685",
    "TwoRingIsolation.lean": "c6136db2cb6147aaafa177457300d452219227da0bfe06da9d7d801be43bb882",
    "README.md": "7d3bdfe17d3777c725fce45ba611e64a7be4348fd8470aa59e7a8e36726f3f6e",
}
THEOREMS = {
    "TwoRingIsolation.lean": "ForeverBrain.two_ring_isolation_invariant",
    "BitemporalLineage.lean": "ForeverBrain.Bitemporal.bitemporal_non_destructive_supersession",
    "StewardReversibility.lean": "ForeverBrain.Steward.steward_compaction_roundtrip_and_preservation",
}


def sources(directory=PROOFS):
    """Verify before parsing. Source edits require explicit review of this fragment."""
    result = {}
    for name, pin in PINS.items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"missing or unsafe proof source: {name}")
        source = path.read_bytes()
        if hashlib.sha256(source).hexdigest() != pin:
            raise ValueError(f"proof digest mismatch: {name}")
        if name in THEOREMS:
            result[name] = source.decode("utf-8")
    return result


def check_kernel(executable: Path):
    """Only launch an explicitly selected local toolchain binary, never an elan shim."""
    binary = executable.resolve(strict=True)
    if binary.name != "lean" or not binary.is_file() or not (binary.parent.parent / "lib/lean").is_dir():
        raise ValueError("select the installed toolchain's bin/lean")
    checks = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in sources().items():
            theorem = THEOREMS[name]
            source = Path(tmp, name)
            source.write_text(content + f"\n#print axioms {theorem}\n", encoding="utf-8")
            proc = subprocess.run([str(binary), name], cwd=tmp, timeout=90, env={"HOME": tmp},
                                  capture_output=True, text=True)
            out = proc.stdout + proc.stderr
            if proc.returncode or theorem not in out or "sorryAx" in out or "error:" in out:
                raise ValueError(f"kernel rejected {name} or omitted axiom report")
            checks[theorem] = out.strip()
    return checks


# Nat subtraction saturates at zero. Option values in this fragment have no
# nested options, so None and a bare value are disjoint. Lists are persistent.
INFIX = {"=": operator.eq, "<": operator.lt, "≤": operator.le, "&&": operator.and_,
         "+": operator.add, "++": operator.add, "-": lambda a, b: max(0, a-b),
         "::": lambda a, b: [a, *b]}
CONSTANTS = {"none": None, "true": True, "false": False, "[]": []}
TOKEN = re.compile(r"\s*(=>|:=|::|\+\+|&&|\[\]|\.?\w+(?:\.\w+)*|\S)")
DEFINITIONS = ("Actor.isOwnerAuthorized", "updateFn", "step", "emptyBrain",
               "markSuperseded", "applyOp", "emptyVault", "knownBy",
               "Entry.isCompactionEligible", "stewardApply", "stewardUndo")


def _bind(pattern, value):
    """Match the exact Lean tuple, option, list and constructor patterns in use."""
    if pattern == ["_", ",", "_"]:
        return {}
    if pattern == [".ring1", ",", "true"]:
        return {} if value == ("ring1", True) else None
    if pattern == ["none"] or pattern == ["[]"]:
        return {} if value == CONSTANTS[pattern[0]] else None
    if pattern[0] == "some":
        return {pattern[1]: value} if value is not None else None
    if "::" in pattern:
        return {pattern[0]: value[0], pattern[2]: value[1:]} if value else None
    if pattern[0].startswith(".") and pattern[0][1:] == value[0] and len(value) == len(pattern):
        return dict(zip(pattern[1:], value[1:]))
    return None


class _Expression:
    """Parse pinned expressions into closures over immutable local environments.

    All infix chains in the chosen definitions contain at most one operator
    per nesting level. Constructor application arity comes from the fragment.
    """

    def __init__(self, body, functions):
        self.functions = functions
        self.tokens = TOKEN.findall(body.strip()) + ["<end>", "<end>"]
        self.pos = 0

    def peek(self):
        return self.tokens[self.pos]

    def take(self, expected=None):
        token = self.peek()
        if expected is not None and expected != token:
            raise ValueError(f"expected {expected}, got {token}")
        self.pos += 1
        return token

    def expression(self):
        left = self.atom()
        if self.peek() in INFIX:
            op = INFIX[self.take()]
            right = self.expression()
            return lambda env: op(left(env), right(env))
        return left

    def atom(self):
        token = self.take()
        if token == "(":
            expr = self.expression()
            self.take(")")
            return expr
        if token == "if":
            cond = self.expression()
            self.take("then")
            yes = self.expression()
            self.take("else")
            no = self.expression()
            return lambda env: yes(env) if cond(env) else no(env)
        if token == "let":
            name = self.take()
            if self.peek() == ":":
                self.take(":")
                self.take("MemoryRecord")
            self.take(":=")
            value, expr = self.expression(), self.expression()
            return lambda env: expr({**env, name: value(env)})
        if token == "fun":
            name = self.take()
            self.take("=>")
            body = self.expression()
            return lambda env: lambda arg: body({**env, name: arg})
        if token == "match":
            return self.match()
        if token == "{":
            return self.record()
        if token == "!":
            term = self.atom()
            return lambda env: not term(env)
        if token.startswith("."):
            return lambda env: token[1:]
        if token == "[]":
            return lambda env: []
        if token in CONSTANTS:
            return lambda env: CONSTANTS[token]
        if token.isdigit():
            return lambda env: int(token)
        if token in ("some", "decide"):
            return self.atom()
        if token in self.functions:
            function = self.functions[token]
            args = [self.atom() for _ in range(function.arity)]
            return lambda env: function(*(arg(env) for arg in args))
        if not re.fullmatch(r"\w+(?:\.\w+)*", token):
            raise ValueError(f"unsupported term: {token}")
        base, *fields = token.split(".")
        def project(env):
            value = env[base]
            for key in fields:
                value = value[key]
            return value

        if fields and fields[-1] in ("map", "filter"):
            method = map if fields.pop() == "map" else filter
            predicate = self.atom()
            return lambda env: list(method(predicate(env), project(env)))
        if fields and fields[-1] in ("isOwnerAuthorized", "isCompactionEligible"):
            method = self.functions[fields.pop()]
            return lambda env: method(project(env))
        if token == "f" or (token == "s.ring2Store" and self.peek() == "src"):
            arg = self.atom()
            return lambda env: project(env)(arg(env))
        return project

    def record(self):
        base = None
        if self.tokens[self.pos+1] == "with":
            base = self.take()
            self.take("with")
        values = {}
        while self.peek() != "}":
            field = self.take()
            self.take(":=")
            values[field] = self.expression()
            if self.peek() == ",":
                self.take(",")
        self.take("}")
        return lambda env: {**(env[base] if base else {}), **{k: v(env) for k, v in values.items()}}

    def match(self):
        items = [self.expression()]
        if self.peek() == ",":
            self.take(",")
            items.append(self.expression())
        self.take("with")
        cases = []
        while self.peek() == "|":
            self.take("|")
            pattern = []
            while self.peek() != "=>":
                pattern.append(self.take())
            self.take("=>")
            cases.append((pattern, self.expression()))

        def evaluate(env):
            value = items[0](env) if len(items) == 1 else tuple(x(env) for x in items)
            for pattern, result in cases:
                bindings = _bind(pattern, value)
                if bindings is not None:
                    return result({**env, **bindings})
            raise ValueError("non-exhaustive Lean constructor match")
        return evaluate


def _definition(name, source, functions):
    header, body = source.split("\ndef " + name + " ", 1)[1].split("\n\n", 1)[0].split(":=", 1)
    params = re.findall(r"\((\w+) :", header)
    parser = _Expression(body, functions)
    evaluate = parser.expression()
    parser.take("<end>")

    def call(*args):
        if len(args) != len(params):
            raise ValueError(f"wrong arity for {name}")
        return evaluate(dict(zip(params, args)))

    call.arity = len(params)
    return call


def _entries(entries):
    return [[e["id"], e["pinned"], e["aged"], e["data"]] for e in entries]


def _same(left, right):
    # Ordinary Python equality silently equates a boolean or a float with a Nat.
    if type(left) is not type(right):
        return False
    if type(right) is list:
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


class Oracle:
    """Compare every observable prefix of each of the three model projections."""

    def __init__(self, directory=PROOFS):
        source = "\n".join(sources(directory).values())
        self.functions = {}
        for name in DEFINITIONS:
            self.functions[name.split(".")[-1]] = _definition(name, source, self.functions)

    def replay(self, trace):
        fn = self.functions
        brain, vault = fn["emptyBrain"](), fn["emptyVault"]()
        hot = [dict(zip(("id", "pinned", "aged", "data"), e)) for e in trace["hot"]]
        state = {"hot": hot, "nextRun": 1, "cold": []}
        rings, revisions, runs = [], [], []
        for op, ring, verified, key, value, dst in trace["ring"]:
            args = [op, key]
            if op.startswith("write"):
                args.append(value)
            elif op == "ingestRing2ToRing1":
                args.append(dst)
            actor = {"ring": f"ring{ring}", "ownerVerified": verified}
            brain = fn["step"](actor, args, brain)
            rings.append([[brain["ring1Store"](k), brain["ring2Store"](k),
                           int(brain["authority"](k)[-1])] for k in range(4)])
        fields = ("id", "topic", "value", "recordedAt", "eventAt", "status", "supersedes")
        if "known_by" in trace and len(trace["known_by"]) != len(trace["vault"]):
            raise AssertionError("missing knownBy projections")
        for index, (op, parent, topic, value, event, dt) in enumerate(trace["vault"]):
            cutoff = vault["clock"]
            args = [op, parent] if op == "correct" else [op]
            vault = fn["applyOp"]([*args, topic, value, event, dt], vault)
            if "known_by" in trace:
                visible = [r["id"] for r in fn["knownBy"](cutoff, vault)]
                if not _same(trace["known_by"][index], visible):
                    raise AssertionError(f"knownBy prefix {index+1} differs from Lean source")
            revisions.append([vault["nextId"], vault["clock"],
                              [[r[key] for key in fields] for r in vault["records"]]])
        for op in trace["steward"]:
            state = fn[{"apply": "stewardApply", "undo": "stewardUndo"}[op]](state)
            runs.append([state["nextRun"], _entries(state["hot"]),
                         [[cp["runId"], _entries(cp["archived"])] for cp in state["cold"]]])
        return [rings, revisions, runs]

    def __call__(self, index, trace):
        actual = self.replay(trace)
        expected = trace["expected"]
        if len(expected) != len(actual):
            raise AssertionError(f"trace {index}: missing model projection")
        for name, observed, reference in zip(("ring", "vault", "steward"), expected, actual):
            if len(observed) != len(reference):
                raise AssertionError(f"trace {index}: {name} step count mismatch")
            for step, (left, right) in enumerate(zip(observed, reference)):
                if not _same(left, right):
                    raise AssertionError(f"trace {index}: {name} prefix {step+1} differs from Lean source")
