#!/usr/bin/env python3
"""Run the coder end to end on a gold JSONL, score with the official score.py, break down errors.

  python src/evaluate.py data/dev_notes.jsonl            # uses whatever keys are in the env
  CODER_PROVIDER=none python src/evaluate.py data/dev_notes.jsonl   # no-key path
  CODER_PROVIDER=groq python src/evaluate.py data/dev_notes.jsonl eval/synth_b.jsonl   # Groq, A+B /100

Gold files may carry extra fields (style, lang, slice); they are used for the breakdown only.
Writes runs/<name>/{predictions.jsonl, per_note.jsonl, stderr.log}.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gold", nargs="+", help="one or more gold JSONL files; pass dev + synth for a /100 score")
    ap.add_argument("--name", default=None)
    ap.add_argument("--show", type=int, default=15, help="print this many misses")
    a = ap.parse_args()

    stem = "+".join(os.path.splitext(os.path.basename(p))[0] for p in a.gold)
    name = a.name or stem + "-" + (os.environ.get("CODER_PROVIDER") or "auto")
    run = os.path.join(ROOT, "runs", name)
    os.makedirs(run, exist_ok=True)
    notes = os.path.join(run, "notes.jsonl")
    gold = [json.loads(l) for p in a.gold for l in open(p, encoding="utf-8") if l.strip()]
    # combined gold keeps each row's "slice" (A by default), so score.py weights A at 75 and B at 25
    gold_path = os.path.join(run, "gold.jsonl")
    with open(gold_path, "w", encoding="utf-8") as f:
        for g in gold:
            f.write(json.dumps(g, ensure_ascii=False) + "\n")
    with open(notes, "w", encoding="utf-8") as f:
        for g in gold:
            f.write(json.dumps({"id": g["id"], "text": g["text"]}, ensure_ascii=False) + "\n")

    pred = os.path.join(run, "predictions.jsonl")
    t = time.time()
    with open(os.path.join(run, "stderr.log"), "w", encoding="utf-8") as err:
        subprocess.run([sys.executable, "-m", "coder", notes, pred], cwd=HERE, stderr=err, check=False)
    took = time.time() - t
    print(open(os.path.join(run, "stderr.log"), encoding="utf-8").read().strip().splitlines()[-3:])

    per = os.path.join(run, "per_note.jsonl")
    subprocess.run([sys.executable, os.path.join(ROOT, "score.py"), "--gold", gold_path, "--pred", pred,
                    "--mms", os.path.join(ROOT, "data", "mms-2026-01.json"), "--per-note", per], check=True)
    print(f"wall time {took:.0f}s for {len(gold)} notes")

    meta = {g["id"]: g for g in gold}
    titles = {r["code"]: r["title"] for r in json.load(open(os.path.join(ROOT, "data", "mms-2026-01.json"), encoding="utf-8"))}
    rows = [json.loads(l) for l in open(per, encoding="utf-8")]
    for key in ("style", "lang", "chapter"):
        groups = defaultdict(lambda: [0, 0, 0])
        for r in rows:
            g = meta[r["id"]]
            k = g.get(key)
            if key == "chapter":
                k = g.get("chapter") or (r["gold"][0][:2] if r["gold"] else "?")
            if k is None:
                continue
            groups[k][0] += 1
            groups[k][1] += r["top1"]
            groups[k][2] += r["top3"]
        if len(groups) > 1:
            print(f"by {key}: " + "  ".join(f"{k}: {v[1]}/{v[2]}/{v[0]}" for k, v in sorted(groups.items())) + "   (top1/top3/n)")
    misses = [r for r in rows if not r["top1"]]
    for r in misses[: a.show]:
        print(f"  {r['id']:>10} gold {r['gold']} {titles.get(r['gold'][0], '')[:45]!r} | got {r['pred']} {titles.get(r['pred'][0] or '', '')[:45]!r}")


if __name__ == "__main__":
    main()
