"""Compatibility imports plus reference-similarity helpers. BOM parsing lives in app.services.bom_parser."""
import math
from collections import Counter
from app.services.bom_parser import parse_bom, normalize, number, ALIASES, HEADER_MAP

def features(text):
    text = normalize(text)
    result = Counter("word:" + word for word in text.split())
    for word in text.split():
        padded = "^" + word + "$"
        for n in (3, 4):
            result.update("char:" + padded[i:i+n] for i in range(len(padded)-n+1))
    return result

def vector(text, idf):
    weighted = {k: (1 + math.log(v)) * idf[k] for k, v in features(text).items() if k in idf}
    norm = math.sqrt(sum(v*v for v in weighted.values()))
    return {k: v/norm for k, v in weighted.items()} if norm else {}

def fit_index(records):
    frequency = Counter()
    for record in records:
        frequency.update(features(record["text"]).keys())
    idf = {k: math.log((1 + len(records))/(1 + n)) + 1 for k, n in sorted(frequency.items())}
    return {"idf": idf, "records": [{**r, "vector": vector(r["text"], idf)} for r in records]}

def rank(index, text, limit=3):
    query = vector(text, index["idf"])
    matches = []
    for record in index["records"]:
        score = sum(value * record["vector"].get(k, 0) for k, value in query.items())
        matches.append({"id": record["id"], "similarity": score})
    return sorted(matches, key=lambda r: (-r["similarity"], r["id"]))[:limit]
