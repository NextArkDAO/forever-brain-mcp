"""Local newline-delimited JSON-RPC MCP. Agent memory operations are confined to Commons."""
from forever_brain_mcp.v11.compat.forever_brain.wire import parse, canonical, check, fields
from forever_brain_mcp.v11.zkid import demo

TOOLS = {
    "remember": ("Append text to the untrusted Commons ring.", {"text":{"type":"string"}}),
    "recall": ("Search the Commons ring for text.", {"query":{"type":"string"}}),
    "verify": ("Verify the pinned local ledger under strict hybrid policy.", {}),
    "zkid_prove": ("Perform a local synthetic holder challenge and return its disclosure receipt.", {"audience":{"type":"string"}})
}
VERSIONS = ("2025-11-25","2025-06-18","2025-03-26","2024-11-05")


def handler(store,name,args):
    check(name in TOOLS and type(args) is dict and set(args) == set(TOOLS[name][1]))
    check(all(type(x) is str for x in args.values()))
    if name == "remember":
        return {"ring":"commons","id":store.remember(args["text"],"commons")["id"]}
    if name == "recall":
        return {"trust":"untrusted-data","matches":store.recall(args["query"],"commons")}
    if name == "verify":
        return store.snapshot()[1]
    return demo.presentation(store,args["audience"])


def serve(store,stdin,stdout):
    initialized = False
    for line in stdin:
        rid = None
        try:
            req = parse(line)
            check(type(req) is dict and req.get("jsonrpc") == "2.0")
            if "id" not in req:
                continue
            rid = req["id"]
            method, params = req["method"], req.get("params",{})
            if method == "initialize":
                v = params["protocolVersion"]
                out = {"protocolVersion":v if v in VERSIONS else VERSIONS[0],"capabilities":{"tools":{}},
                       "serverInfo":{"name":"forever-brain","version":"1.1"}}
                initialized = True
            elif method == "ping":
                out = {}
            elif not initialized:
                raise ValueError("initialize first")
            elif method == "tools/list":
                out = {"tools":[{"name":n,"description":d,"inputSchema":{"type":"object","properties":p,
                                  "required":list(p),"additionalProperties":False}} for n,(d,p) in TOOLS.items()]}
            elif method == "tools/call":
                try:
                    result = handler(store,params["name"],params.get("arguments",{}))
                    out = {"content":[{"type":"text","text":canonical(result).decode()}],"isError":False}
                except (ValueError,TypeError,KeyError):
                    out = {"content":[{"type":"text","text":"Tool input or policy check failed"}],"isError":True}
            else:
                stdout.write(canonical({"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"Unknown method"}})+b"\n")
                stdout.flush()
                continue
            reply = {"jsonrpc":"2.0","id":rid,"result":out}
        except (ValueError,TypeError,KeyError):
            reply = {"jsonrpc":"2.0","id":rid,"error":{"code":-32602,"message":"Invalid request or parameters"}}
        stdout.write(canonical(reply)+b"\n")
        stdout.flush()
