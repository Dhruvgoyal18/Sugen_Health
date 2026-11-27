#!/usr/bin/env python3
"""Fetch every MMS 2026-01 category from the WHO ICD API (v2) into src/icd_details.jsonl.

Dev-time only (the grading run has no network to WHO). Credentials come from the environment,
never from the repo:  ICD_CLIENT_ID, ICD_CLIENT_SECRET  (register at https://icd.who.int/icdapi).

  python src/fetch_who.py                 # all codes in data/mms-2026-01.json, resumable
  python src/fetch_who.py --limit 3       # smoke test

Output lines: {"code", "uri", "data": <linearization entity JSON>}; then run src/build_assets.py.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOKEN_URL = "https://icdaccessmanagement.who.int/connect/token"
RELEASE = "2026-01"


class Token:
    def __init__(self, cid, secret):
        self.cid, self.secret, self.tok, self.exp = cid, secret, None, 0

    def get(self):
        if not self.tok or time.time() > self.exp - 120:
            r = requests.post(TOKEN_URL, data={"grant_type": "client_credentials", "scope": "icdapi_access"},
                              auth=(self.cid, self.secret), timeout=30)
            r.raise_for_status()
            j = r.json()
            self.tok, self.exp = j["access_token"], time.time() + int(j.get("expires_in", 3600))
        return self.tok


def entity_url(uri):
    # http://id.who.int/icd/release/11/mms/123 -> https://id.who.int/icd/release/11/2026-01/mms/123
    return uri.replace("http://", "https://").replace("/release/11/mms/", f"/release/11/{RELEASE}/mms/")


def fetch(row, token, lang="en"):
    for attempt in range(5):
        try:
            r = requests.get(entity_url(row["uri"]), timeout=30, headers={
                "Authorization": f"Bearer {token.get()}", "Accept": "application/json",
                "Accept-Language": lang, "API-Version": "v2"})
            if r.status_code == 200:
                data = r.json()
                if lang != "en":  # slim: only the vocabulary, tagged with the language WHO really served
                    data = {k: data.get(k) for k in ("title", "indexTerm", "inclusion") if data.get(k)}
                return {"code": row["code"], "uri": row["uri"], "lang": lang, "data": data}
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            return {"code": row["code"], "uri": row["uri"], "data": {}, "error": r.status_code}
        except requests.RequestException:
            time.sleep(2 ** attempt)
    return {"code": row["code"], "uri": row["uri"], "data": {}, "error": "retries exhausted"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="en", help="WHO language code, comma-separated list (es,fr,pt,zh,ru), or 'all' for every non-English language")
    ap.add_argument("--out", default=None, help="default icd_details.jsonl (en) or icd_details_<lang>.jsonl")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    if a.lang == "all" or "," in a.lang:  # e.g. --lang es,fr,pt,zh,ru
        for lg in (ALL_LANGS if a.lang == "all" else a.lang.split(",")):
            a.lang, a.out = lg, None
            run(a)
        return
    run(a)


ALL_LANGS = ["ar", "cs", "de", "es", "fr", "kk", "la", "pt", "ru", "sk", "sv", "tr", "uz", "zh"]


def run(a):
    if a.out is None:
        a.out = os.path.join(HERE, "icd_details.jsonl" if a.lang == "en" else f"icd_details_{a.lang}.jsonl")
    cid, secret = os.environ.get("ICD_CLIENT_ID"), os.environ.get("ICD_CLIENT_SECRET")
    if not cid or not secret:
        sys.exit("set ICD_CLIENT_ID and ICD_CLIENT_SECRET")
    with open(os.path.join(ROOT, "data", "mms-2026-01.json"), encoding="utf-8") as f:
        rows = json.load(f)
    done = set()
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            done = {json.loads(l)["code"] for l in f if l.strip()}
    todo = [r for r in rows if r["code"] not in done]
    if a.limit:
        todo = todo[: a.limit]
    print(f"[{a.lang}] {len(done)} cached, fetching {len(todo)}")
    token = Token(cid, secret)
    token.get()
    errors = 0
    with open(a.out, "a", encoding="utf-8") as out, ThreadPoolExecutor(a.workers) as pool:
        for i, rec in enumerate(pool.map(lambda r: fetch(r, token, a.lang), todo), 1):
            if rec.get("error"):
                errors += 1
                continue  # not written, so a re-run retries it
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if i % 500 == 0:
                out.flush()
                print(f"{i}/{len(todo)}")
    print(f"done, {errors} errors (re-run to retry)")


if __name__ == "__main__":
    main()
