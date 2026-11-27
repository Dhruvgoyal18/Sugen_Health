#!/usr/bin/env python3
"""Fetch the code-less parent *blocks* of every scoring category from the WHO ICD API.

Why: WHO's browser shows "Exclusions from above levels" for a code. Those exclusions live on the
ancestor blocks (e.g. "Bacterial intestinal infections"), which are not scoring codes, so they are
absent from src/icd_details.jsonl. This script walks the `parent` links of the dump, fetches every
ancestor that is not in the dump, and writes them to src/icd_blocks.jsonl. build_assets.py then
adds `excludes_inherited` to each code.

Dev-time only (the grading run has no network to WHO). Needs ICD_CLIENT_ID / ICD_CLIENT_SECRET.
  python src/fetch_blocks.py            # resumable
  python src/fetch_blocks.py --limit 5  # smoke test
Then:  python src/build_assets.py
"""
import argparse
import json
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_who import Token, entity_url  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def get(url, token):
    import time
    for attempt in range(5):
        try:
            r = requests.get(url, timeout=30, headers={
                "Authorization": f"Bearer {token.get()}", "Accept": "application/json",
                "Accept-Language": "en", "API-Version": "v2"})
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            return None
        except requests.RequestException:
            time.sleep(2 ** attempt)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--details", default=os.path.join(HERE, "icd_details.jsonl"))
    ap.add_argument("--out", default=os.path.join(HERE, "icd_blocks.jsonl"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    cid, secret = os.environ.get("ICD_CLIENT_ID"), os.environ.get("ICD_CLIENT_SECRET")
    if not cid or not secret:
        sys.exit("set ICD_CLIENT_ID and ICD_CLIENT_SECRET")

    known = set()   # @id of everything we already hold
    frontier = []   # parent ids still to fetch
    with open(a.details, encoding="utf-8") as f:
        rows = [json.loads(l)["data"] for l in f if l.strip()]
    for d in rows:
        if d.get("@id"):
            known.add(d["@id"])
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            for l in f:
                if l.strip():
                    known.add(json.loads(l)["data"]["@id"])
    for d in rows:
        frontier += [p for p in d.get("parent", []) if p not in known]
    frontier = list(dict.fromkeys(frontier))
    print(f"{len(frontier)} parent blocks to fetch")
    token = Token(cid, secret)
    n = 0
    with open(a.out, "a", encoding="utf-8") as out:
        while frontier:
            if a.limit and n >= a.limit:
                break
            pid = frontier.pop(0)
            if pid in known:
                continue
            data = get(entity_url(pid), token)
            if data is None:
                print(f"failed: {pid} (re-run to retry)")
                continue
            known.add(pid)
            out.write(json.dumps({"id": pid, "data": data}, ensure_ascii=False) + "\n")
            n += 1
            frontier += [p for p in data.get("parent", []) if p not in known]  # blocks nest
    print(f"fetched {n} blocks -> {a.out}")


if __name__ == "__main__":
    main()
