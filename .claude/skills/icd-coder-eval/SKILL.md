---
name: icd-coder-eval
description: Evaluate, regression-check and pre-submit-check the ICD-11 coder in this repo. Use whenever a change touches src/coder (prompts, retrieval, rules, models), before reporting any score, and before building the submission bundle.
---

# ICD-11 coder: evaluation and submission checks

The grader runs the system unmodified on 300 hidden notes and scores with `score.py`:
75 pts for notes like `data/dev_notes.jsonl` (slice A), 25 pts for other chapters and languages (slice B).
Never tune on a single note; every change is judged on both sets below.

## 1. Evaluate a change (always both sets, both paths)

From the repo root:

```bash
# no-key path (must never regress: it is also the fallback for every LLM failure)
CODER_PROVIDER=none python src/evaluate.py data/dev_notes.jsonl --name dev-nokey
CODER_PROVIDER=none python src/evaluate.py eval/synth_b.jsonl  --name synth-nokey

# LLM path (needs OPENAI_API_KEY or ANTHROPIC_API_KEY in the environment; costs ~$0.2 per run)
python src/evaluate.py data/dev_notes.jsonl --name dev-llm
python src/evaluate.py eval/synth_b.jsonl  --name synth-llm
```

`evaluate.py` runs the real entry point (`python -m coder`), scores with the untouched `score.py`,
and prints breakdowns by style, language and chapter plus the first misses. Outputs land in
`runs/<name>/` (predictions, per-note results, stderr log with spend).

Report: SCORE lines, the per-style/per-language rows, wall time, and LLM spend from the log
(`spent $X in N calls`). A run costing more than $0.25 per 100 notes is a regression even if accuracy rises.

## 2. Read the misses before changing anything

For each miss decide which stage failed, because the fix differs:
- gold not in the candidate list -> retrieval/query problem (`coder/retrieve.py`, `coder/lexical.py`, extract prompt queries)
- gold in candidates but not chosen -> selection prompt / specificity rule (`coder/prompts.py`)
- wrong condition entirely (ruled-out dx, comorbidity) -> extraction rules / negation (`coder/text.py`, EXTRACT prompt)

## 3. Record the decision

Append an entry to `DECISIONS.md` for every real choice: date/time, commit, decision + options,
the measured numbers that decided it, what to revisit. Commit it with the code it describes.

## 4. Pre-submission checklist (all must pass)

1. Assets present: `src/coder/assets/codes.json.gz`, `emb_e5s.npy`, `emb_e5s.codes.txt`.
   Rebuild with `python src/build_assets.py` and `cd src && python -m coder.dense build` (~10 min CPU).
2. Fresh clone builds: `git clone <bundle> /tmp/x && cd /tmp/x && docker compose build`.
3. No-key run: put notes in `in/notes.jsonl`, then
   `docker compose run coder /in/notes.jsonl /out/predictions.jsonl` with no keys set;
   every id present, every code valid (`python score.py --gold ... --pred out/predictions.jsonl --mms data/mms-2026-01.json`).
4. Keyed run through the same command with `OPENAI_API_KEY` set; check the log line `llm: using ...`.
5. No secrets in the repo: `git grep -nI -e "sk-" -e "ICD_CLIENT_SECRET=" -e "ClientSecret"` returns nothing.
6. README dev score and estimate match the latest `runs/` numbers; `DECISIONS.md` entries reference real commits.
7. Bundle: `git bundle create <name>.bundle --all`, then `git clone <name>.bundle /tmp/verify` succeeds.
