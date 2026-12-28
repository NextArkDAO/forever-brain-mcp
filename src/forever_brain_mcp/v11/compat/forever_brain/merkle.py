from .wire import check, digest_id, fields, hash_id, integer


def ordered(ids):
    result = sorted(ids)
    check(all(digest_id(i) for i in result) and len(set(result)) == len(result))
    return result


def leaves(ids):
    return [hash_id("leaf", bytes.fromhex(i)) for i in ordered(ids)]


def branch(left, right):
    return hash_id("node", bytes.fromhex(left + right))


def ascend(nodes):
    return [branch(nodes[i], nodes[i + 1]) if i + 1 < len(nodes) else nodes[i]
            for i in range(0, len(nodes), 2)]


def root(ids):
    nodes = leaves(ids)
    while len(nodes) > 1:
        nodes = ascend(nodes)
    return nodes[0] if nodes else hash_id("empty")


def proof(ids, eid):
    ids = ordered(ids)
    i = ids.index(eid)
    p = {"id": eid, "index": i, "count": len(ids), "siblings": []}
    nodes = leaves(ids)
    while len(nodes) > 1:
        if i ^ 1 < len(nodes):
            p["siblings"].append(nodes[i ^ 1])
        i //= 2
        nodes = ascend(nodes)
    return p


def verify_proof(p, trusted_root):
    fields(p, "id index count siblings")
    check(digest_id(p["id"]) and digest_id(trusted_root) and integer(p["count"], 1)
          and integer(p["index"], 0, p["count"] - 1) and type(p["siblings"]) is list
          and all(digest_id(s) for s in p["siblings"]))
    i, n, offset = p["index"], p["count"], 0
    current = hash_id("leaf", bytes.fromhex(p["id"]))
    while n > 1:
        if i ^ 1 < n:
            if offset >= len(p["siblings"]):
                return False
            other = p["siblings"][offset]
            current = branch(other, current) if i % 2 else branch(current, other)
            offset += 1
        i, n = i // 2, (n + 1) // 2
    return offset == len(p["siblings"]) and current == trusted_root
