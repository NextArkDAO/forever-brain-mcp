import hashlib
import math
import re
from collections import Counter
from functools import lru_cache
from .engine import graph
from .wire import RINGS, check, ident, integer


def terms(text):
    return [s.lower() for s in re.findall(r"[A-Za-z0-9]+", text)]


@lru_cache(maxsize=2048)
def vector(text):
    normalized = re.sub(r"[\x09-\x0d ]+", " ", re.sub("[A-Z]", lambda m: m[0].lower(), text)).strip(" ")
    chars = "^" + normalized + "$"
    result = [0] * 128
    for i in range(max(1, len(chars) - 2)):
        h = hashlib.sha256(chars[i:i+3].encode()).digest()
        result[h[0] & 127] += 1 if h[1] & 1 else -1
    return result


def cosine(a, b):
    norm = math.sqrt(sum(i*i for i in a) * sum(i*i for i in b))
    return sum(x*y for x, y in zip(a, b)) / norm if norm else 0


def recall(state, ring, topic, query, now, limit=10, disclosure=False):
    check(ring in RINGS and (topic is None or ident(topic)) and integer(now)
          and integer(limit, 1, 100) and type(query) is str and len(query.encode()) <= 4096)
    _, heads = graph(state["events"])
    by_id = {e["id"]: e["body"] for e in state["events"]}
    docs = []
    for (r, t, _), ids in heads.items():
        if r != ring or (topic is not None and t != topic) or (disclosure and len(ids) != 1):
            continue
        for i in ids:
            b = by_id[i]
            if b["op"] != "tombstone":
                docs.append((i, b, len(ids) > 1, terms(b["text"])))
    avg = sum(len(d[3]) for d in docs) / max(1, len(docs)) or 1
    frequencies = Counter(t for d in docs for t in set(d[3]))
    q, qv, rows = sorted(set(terms(query))), vector(query), []
    for eid, b, conflict, tokens in docs:
        counts = Counter(tokens)
        bm = 0.0
        for t in q:
            f = counts[t]
            if f:
                df = frequencies[t]
                bm += math.log1p((len(docs)-df+0.5)/(df+0.5)) * f*2.2 / (f+1.2*(0.25+0.75*len(tokens)/avg))
        sim = max(0.0, cosine(qv, vector(b["text"]))) if query else 0.0
        if query and bm == 0 and sim == 0:
            continue
        age = max(0, now - b["recordedAt"])
        recency = 1 / (1 + age/2592000000)
        authority = (b["authority"]/100) / (1 + age/15552000000)
        score = 0.58*bm/(1+bm) + 0.30*sim + 0.08*recency + 0.04*authority
        quant = lambda n: math.floor(n*1000000 + 0.5)
        rows.append({"id": eid, "record": b["record"], "topic": b["topic"], "text": b["text"],
                     "ring": ring, "trust": "untrusted-data" if ring == "commons" else "owner-data",
                     "conflict": conflict, "score": quant(score), "bm25": quant(bm), "cosine": quant(sim)})
    return sorted(rows, key=lambda r: (-r["score"], r["id"]))[:limit]
