#!/usr/bin/env python3
"""Flatten the raw WHO ICD-11 API dump into the compact code book the coder ships with.

Dev-time only. Inputs:
  data/mms-2026-01.json         the scoring code list (code, title, chapter, leaf, residual, depth, uri)
  src/icd_details.jsonl         one ICD API v2 linearization entity per code (fetched with tools/fetch_who.py)
Output:
  src/coder/assets/codes.json.gz

Each output record:
  code, title, chapter, leaf, residual, depth, parent (code or null),
  terms        index terms + inclusions (clinician vocabulary, de-duplicated, title first)
  definition   WHO definition, trimmed
  note         coding note, trimmed
  excludes     [codes] this category tells you to code elsewhere
"""
import argparse
import gzip
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def val(x):
    if isinstance(x, dict):
        return (x.get("@value") or "").strip()
    return (x or "").strip() if isinstance(x, str) else ""


def label(item):
    return val(item.get("label")) if isinstance(item, dict) else ""


def trim(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mms", default=os.path.join(ROOT, "data", "mms-2026-01.json"))
    ap.add_argument("--details", default=os.path.join(HERE, "icd_details.jsonl"))
    ap.add_argument("--blocks", default=os.path.join(HERE, "icd_blocks.jsonl"),
                    help="optional: parent block entities from fetch_blocks.py (adds block-level exclusions)")
    ap.add_argument("--out", default=os.path.join(HERE, "coder", "assets", "codes.json.gz"))
    a = ap.parse_args()

    with open(a.mms, encoding="utf-8") as f:
        mms = json.load(f)
    details = {}
    with open(a.details, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            details[r["code"]] = r.get("data") or {}

    id2code = {}
    for code, d in details.items():
        if d.get("@id"):
            id2code[d["@id"]] = code

    # Entities by @id: the scoring codes plus (if fetched) the code-less parent blocks.
    ent = {d["@id"]: d for d in details.values() if d.get("@id")}
    nblocks = 0
    if os.path.exists(a.blocks):
        with open(a.blocks, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("data", {}).get("@id"):
                    ent[r["data"]["@id"]] = r["data"]
                    nblocks += 1

    def exclusion_codes(entity):
        return [id2code[e["linearizationReference"]] for e in entity.get("exclusion", [])
                if e.get("linearizationReference") in id2code]

    def inherited(entity, code):
        """Exclusions declared on every ancestor (code or block): WHO's 'Exclusions from above levels'."""
        found, seen, stack = [], set(), list(entity.get("parent", []))
        while stack:
            pid = stack.pop(0)
            if pid in seen or pid not in ent:
                continue
            seen.add(pid)
            for c in exclusion_codes(ent[pid]):
                if c != code and c not in found:
                    found.append(c)
            stack.extend(ent[pid].get("parent", []))
        return found

    # Optional translated vocabulary (fetch_who.py --lang X). Keep only labels WHO served in that language.
    xterms = {}
    langs = []
    for fn in sorted(os.listdir(HERE)):
        m = re.match(r"icd_details_([a-z]{2})\.jsonl$", fn)
        if not m:
            continue
        lg = m.group(1)
        langs.append(lg)
        with open(os.path.join(HERE, fn), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                d = r.get("data") or {}
                items = [d.get("title")] + [i.get("label") for i in d.get("indexTerm", [])] + \
                        [i.get("label") for i in d.get("inclusion", [])]
                for it in items:
                    if isinstance(it, dict) and it.get("@language") == lg and it.get("@value", "").strip():
                        xterms.setdefault(r["code"], []).append(it["@value"].strip())

    out = []
    missing = 0
    for row in mms:
        code = row["code"]
        d = details.get(code)
        if d is None:
            missing += 1
            d = {}
        title = row["title"]
        terms, seen = [], set()
        for t in [title] + [label(i) for i in d.get("indexTerm", [])] + [label(i) for i in d.get("inclusion", [])]:
            k = t.lower()
            if t and k not in seen:
                seen.add(k)
                terms.append(t)
        parent = None
        for p in d.get("parent", []):
            if p in id2code:
                parent = id2code[p]
                break
        excludes = []
        for e in d.get("exclusion", []):
            ref = e.get("linearizationReference")
            c = id2code.get(ref)
            if c and c not in excludes:
                excludes.append(c)
        out.append({
            "code": code,
            "title": title,
            "chapter": row["chapter"],
            "leaf": bool(row["leaf"]),
            "residual": bool(row["residual"]),
            "depth": row["depth"],
            "parent": parent,
            "terms": terms,
            "definition": trim(val(d.get("definition")), 400),
            "note": trim(val(d.get("codingNote")), 300),
            "terms_x": list(dict.fromkeys(xterms.get(code, []))),
            "excludes": excludes,
            "excludes_inherited": [c for c in inherited(d, code) if c not in excludes],
        })

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"translated vocabulary: languages {langs}, codes with terms_x: {sum(1 for r in out if r['terms_x'])}")
    n_inh = sum(1 for r in out if r["excludes_inherited"])
    print(f"wrote {len(out)} codes to {a.out} (missing details: {missing}; block entities: {nblocks}; "
          f"codes with inherited exclusions: {n_inh})")


if __name__ == "__main__":
    main()
