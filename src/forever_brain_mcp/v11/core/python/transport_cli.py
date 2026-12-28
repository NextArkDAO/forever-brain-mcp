"""Offline file adapters. Destinations must be new; recovery shares have separate destinations."""
import os
from contextlib import closing
from pathlib import Path
from forever_brain_mcp.v11.compat.forever_brain import engine
from forever_brain_mcp.v11.compat.forever_brain.client import Vault as SolarVault
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, parse, check
from forever_brain_mcp.v11.core.python.vault import Store, backup_history, recover_history, export_delta, merge_delta
from forever_brain_mcp.v11.crypto import transfers

COMMANDS = ("transport-key","backup","recover-history","tc-wrap","tc-open",
            "export-delta","apply-delta","solar-summary","solar-offer","solar-apply")


def register(sub):
    for name in COMMANDS:
        p = sub.add_parser(name)
        p.add_argument("--out",type=Path,required=True)
        if name not in ("transport-key","backup","export-delta"):
            p.add_argument("--pin",required=True)
        if name in ("backup","tc-wrap","recover-history","tc-open"):
            p.add_argument("--holders",type=Path,nargs=3 if name in ("backup","tc-wrap") else 2,required=True)
        if name in ("recover-history","tc-open","tc-wrap","apply-delta","solar-apply","solar-offer"):
            p.add_argument("input",type=Path)
        if name in ("export-delta","apply-delta","solar-offer","solar-apply"):
            p.add_argument("--key-file",type=Path,required=True)
        if name == "export-delta":
            p.add_argument("--known",type=int,default=0)
        if name == "apply-delta":
            p.add_argument("--base",type=Path)
        if name == "recover-history":
            p.add_argument("--tip")
        if name.startswith("solar-"):
            p.add_argument("--source",type=Path,required=True)


def publish_new(items):
    claimed = []
    paths = [p.resolve() for p,_ in items]
    check(len(set(paths)) == len(paths), "destinations must be distinct")
    try:
        for p,data in items:
            fd = os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            claimed.append(p)
            with os.fdopen(fd,"wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
    except BaseException:
        for p in claimed:
            p.unlink()
        raise


def operate(a):
    cmd = a.command
    if cmd == "transport-key":
        publish_new([(a.out,os.urandom(32))])
        return {"created":str(a.out)}
    if cmd in ("backup","export-delta"):
        check(a.vault is not None,"supply --vault")
        with closing(Store(a.vault)) as store:
            if cmd == "backup":
                packet, holders = backup_history(store)
            else:
                packet = export_delta(store.snapshot()[0],store.pin,a.known,a.key_file.read_bytes())
        data = canonical(packet)
    elif cmd == "tc-wrap":
        packet, holders = transfers.wrap_time_capsule(a.input.read_bytes(),a.pin)
        data = canonical(packet)
    elif cmd in ("tc-open","recover-history"):
        packet, shares = parse(a.input.read_bytes()), [parse(p.read_bytes()) for p in a.holders]
        data = (transfers.unwrap_time_capsule(packet,shares,a.pin) if cmd == "tc-open" else
                canonical(recover_history(packet,shares,a.pin,a.tip)))
    elif cmd == "apply-delta":
        view = parse(a.base.read_bytes()) if a.base else None
        data = canonical(merge_delta(view,a.pin,a.key_file.read_bytes(),parse(a.input.read_bytes())))
    else:
        state = SolarVault(a.source).read() if a.source.is_dir() else parse(a.source.read_bytes())
        engine.audit(state,a.pin)
        if cmd == "solar-summary":
            data = canonical(engine.summary(state))
        elif cmd == "solar-offer":
            data = canonical(transfers.offer(state,parse(a.input.read_bytes()),a.key_file.read_bytes(),a.pin))
        else:
            data = canonical(transfers.accept(state,a.key_file.read_bytes(),parse(a.input.read_bytes()),a.pin))
    items = [(a.out,data)]
    if cmd in ("backup","tc-wrap"):
        items.extend((p,canonical(share)) for p,share in zip(a.holders,holders))
    publish_new(items)
    return {"output":str(a.out),"bytes":len(data)}
