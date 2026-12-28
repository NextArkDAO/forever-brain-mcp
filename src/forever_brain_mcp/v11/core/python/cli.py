import argparse
import sqlite3
import sys
from pathlib import Path
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, check, parse
from forever_brain_mcp.v11.core.python import hybrid, transport_cli
from forever_brain_mcp.v11.core.python.vault import Store, checkpoint, verify_view
from forever_brain_mcp.v11.zkid import demo


def parser():
    p = argparse.ArgumentParser(prog="fb",description="Offline Forever Brain v1.1")
    p.add_argument("--vault",type=Path,help="explicit local vault directory")
    sub = p.add_subparsers(dest="command",required=True)
    init = sub.add_parser("init")
    init.add_argument("--height",type=int,choices=range(2,9),default=3)
    init.add_argument("--suite",choices=tuple(hybrid.SUITES),default=hybrid.SUITE)
    for verb in ("remember","recall"):
        cmd = sub.add_parser(verb)
        cmd.add_argument("text")
        cmd.add_argument("--ring",choices=("private","commons"),default="private")
    for verb in ("verify","crypto-audit"):
        cmd = sub.add_parser(verb)
        cmd.add_argument("--strict-pqc",action="store_true")
        cmd.add_argument("--pin")
        cmd.add_argument("--tip")
        cmd.add_argument("--legacy",type=Path)
        cmd.add_argument("--legacy-pin")
    cmd = sub.add_parser("migrate-pqc")
    cmd.add_argument("source",type=Path,help="Solar1 replica directory or authenticated state export")
    cmd.add_argument("--legacy-pin",required=True)
    cmd = sub.add_parser("rotate")
    cmd.add_argument("--suite",choices=tuple(hybrid.SUITES),required=True)
    sub.add_parser("zkid-demo-enroll")
    cmd = sub.add_parser("zkid-prove")
    cmd.add_argument("--audience",default="offline-drop-in")
    cmd.add_argument("--full",action="store_true")
    sub.add_parser("export-history",help="write signed owner-readable history to stdout")
    cmd = sub.add_parser("verify-history")
    cmd.add_argument("file",type=Path)
    cmd.add_argument("--pin",required=True)
    cmd.add_argument("--tip")
    cmd.add_argument("--strict-pqc",action="store_true")
    transport_cli.register(sub)
    sub.add_parser("mcp")
    return p


def inspect(s,a):
    with s.transaction(False):
        view, result = s.checked_view(a.pin,a.tip)
        writer = s.get("signer/writer") if a.command == "crypto-audit" else None
    if a.legacy is not None or a.legacy_pin is not None:
        check(a.legacy is not None and a.legacy_pin,"supply legacy source and pin together")
        source = checkpoint(a.legacy,a.legacy_pin)
        check(any(e["kind"] == "checkpoint" and e["body"]["payload"] == source for e in view["entries"]),
              "legacy inventory has no matching checkpoint")
        result["rechecked_checkpoint"] = source
    if a.command == "crypto-audit":
        result["writer_slots_left"] = (1 << writer["key"]["height"]) - writer["next"]
        result["rotation_reserve"] = 1
        result["historic_suites"] = sorted({e["sig_suite"] for e in view["entries"]})
        result["legacy_checkpoints"] = [e["body"]["payload"] for e in view["entries"] if e["kind"] == "checkpoint"]
    result["strict_pqc"] = True  # the policy floor for every v1.1 verification path
    return result


def run(a):
    if a.command in transport_cli.COMMANDS:
        return transport_cli.operate(a)
    if a.command == "verify-history":
        return verify_view(parse(a.file.read_bytes()),a.pin,a.tip)
    check(a.vault is not None,"supply --vault before the command")
    if a.command == "crypto-audit" and not (a.vault/"local.key").exists() and a.legacy_pin and a.legacy is None:
        check(not a.strict_pqc,"unanchored Solar1 history has no post-quantum signature")
        return {"legacy":checkpoint(a.vault,a.legacy_pin),"signature":"ed25519","strict_pqc":False}
    s = Store.create(a.vault,a.height,a.suite) if a.command == "init" else Store(a.vault)
    try:
        if a.command == "init":
            return {"pin":s.pin,"schema_v":hybrid.SCHEMA,"sig_suite":a.suite}
        if a.command == "remember":
            e = s.remember(a.text,a.ring)
            return {"id":e["id"],"sig_suite":e["sig_suite"],"leaf":e["sig"]["leaf"]}
        if a.command == "recall":
            return s.recall(a.text,a.ring)
        if a.command in ("verify","crypto-audit"):
            return inspect(s,a)
        if a.command == "migrate-pqc":
            e = s.migrate(a.source,a.legacy_pin)
            return {"checkpoint_id":e["id"],"legacy":e["body"]["payload"]}
        if a.command == "rotate":
            return {"rotation":s.rotate(a.suite)["id"]}
        if a.command == "export-history":
            return s.snapshot()[0]
        if a.command == "zkid-demo-enroll":
            return demo.setup(s)
        if a.command == "zkid-prove":
            return demo.presentation(s,a.audience,a.full)
        if a.command == "mcp":
            from forever_brain_mcp.v11.quickstart.mcp_stdio import serve
            serve(s,sys.stdin.buffer,sys.stdout.buffer)
    finally:
        s.close()


def main():
    try:
        result = run(parser().parse_args())
        if result is not None:
            sys.stdout.buffer.write(canonical(result) + b"\n")
        return 0
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,sqlite3.Error) as error:
        print("fb:",str(error),file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
