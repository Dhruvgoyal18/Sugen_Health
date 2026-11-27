# ICD-11 coder

Reads an outpatient note (typed SOAP, one-liner or scribe transcript, any language) and proposes up to three ICD-11 MMS 2026-01 codes.

```
docker compose run coder /in/notes.jsonl /out/predictions.jsonl     # ./in and ./out are mounted
```

**How it works.** (1) A rule reader finds the clinician's own diagnosis (`A:`, `Imp:`, `Dx`, "this is…") and drops excluded or negated mentions. (2) An LLM call turns the note into an English primary diagnosis plus search phrases. (3) Hybrid retrieval (WHO index-term matcher + multilingual-e5-small, rank-fused) returns ~40 leaf candidates, always including the siblings (`.Z` / specific children) of the top families. (4) A second LLM call picks up to 3 codes from that list. (5) Every code is validated against the MMS file and backfilled from retrieval. With no key, or after any LLM failure, steps 2 and 4 are skipped for that note. Spend is capped at $0.80 by reserving worst-case cost before each call. Predictions are flushed per note, and a final sweep guarantees every id gets a line.

**Groq.** Set `GROQ_API_KEY` (and optionally `CODER_PROVIDER=groq`) to run steps 2 and 4 on Groq's OpenAI-compatible API. The default model is `openai/gpt-oss-120b`; override with `CODER_GROQ_MODELS=llama-3.3-70b-versatile,...`. Groq runs with 2 worker threads by default (`CODER_WORKERS`) because of its rate limits. The grading box only reaches api.openai.com and api.anthropic.com, so Groq is for local evaluation only.

```
CODER_PROVIDER=groq python src/evaluate.py data/dev_notes.jsonl eval/synth_b.jsonl --name total-groq   # slice A + B, scored /100
```

## Scores

| Set | Path | top-1 | top-3 | Points |
|---|---|---|---|---|
| Dev (60 notes, slice A) | no key | 0.650 | 0.800 | **52.5 / 75** |
| Synthetic B (71 notes) | no key | 0.408 | 0.592 | 11.7 / 25 |
| Dev | OpenAI | _pending live run_ | | |
| Synthetic B | OpenAI | _pending live run_ | | |

**Estimate of hidden score:** _to be set after the keyed run_. The no-key floor is about 52 (core) + 8–11 (generalisation) ≈ 60–63 / 100. The synthetic set flatters the system, because the same tooling wrote both, so I discount it.

## Data added

- **WHO ICD-11 API v2** linearization entities for all 18,375 MMS 2026-01 categories: index terms (~98k), inclusions, definitions, coding notes, exclusions (resolved to codes) and parents. Fetched with `src/fetch_who.py` (OAuth client credentials from the WHO ICD API portal, read from env vars). The fetch script reproduced sampled entities byte-identically. Flattened by `src/build_assets.py` into `src/coder/assets/codes.json.gz`. The raw 42 MB dump is not committed.
- **intfloat/multilingual-e5-small** (Hugging Face) for dense retrieval. Code vectors are precomputed (`python -m coder.dense build`) and shipped. Model weights are downloaded at `docker compose build`, and the container runs offline.

## Evaluation beyond the 60 dev notes

`eval/synth_b.jsonl`: 71 notes I wrote (with Claude Code) across 20 chapters, 9 languages (en, es, fr, pt, de, sw, hi incl. romanised Hindi, ar, zh) and all three styles. Gold codes were chosen from the MMS list first, and the generator refuses invalid or non-leaf gold. `src/evaluate.py` runs the real entry point, scores with the unmodified `score.py`, and breaks results down by style, language and chapter. A mock-LLM run checks the plumbing and measures the candidate-recall ceiling: given a correct English diagnosis, the gold code is among the candidates for 60/60 dev and 71/71 synthetic notes. Edge cases are tested too: malformed lines, missing ids, null or empty text, duplicate ids, and a 40k-character note.

## Where the AI tooling was wrong, and how it was caught

The first version of the runner used `MG2Z` as its last-resort fallback code. It looked like a plausible ICD-11 code, but it is not in `mms-2026-01.json`, so every fallback note would have scored as an invalid code. Checking each hard-coded code against the MMS file caught it, and the fix (`CA07.0`, `1A40.Z`, `QA0Z`) is logged as DECISIONS #10. A second catch: the generated diagnosis regex let `A` match the article "a", which turned "…about a week." into a diagnosis. Reading the extracted segments for every dev note exposed it (#4).

## Layout

`src/coder/` is the shipped package (`__main__` runner, `pipeline`, `retrieve`, `lexical`, `dense`, `llm`, `prompts`, `text`, `assets/`). `src/evaluate.py`, `src/build_assets.py` and `src/fetch_who.py` are dev tools. `eval/` holds the synthetic set. `DECISIONS.md` is the decision log. `.claude/skills/icd-coder-eval` is the evaluation and pre-submit checklist used while building.

Hours spent: _fill in_
