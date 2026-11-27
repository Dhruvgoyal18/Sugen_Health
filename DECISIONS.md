# Decision log

Times are the dev machine's local time. "Commit" is the commit that carries the change. The repository was re-initialised on 2026-11-27 (see #22), so the early work is grouped into a few commits; the dates below are the real working times.

---

### 1. 2026-11-22 03:30 · Commit: `44e434d` · Retrieval + LLM selection, not LLM-only
**Decision.** Generate candidates from the official code list, let an LLM choose among them, validate every output code against `mms-2026-01.json`.
**Options.** (a) LLM writes codes from memory; (b) fine-tune / classifier on 60 notes; (c) retrieve-then-select.
**Evidence.** A code outside the MMS list scores 0, and models mis-remember ICD-11 codes (ICD-10 habits). 60 notes cannot train a classifier over ~16k leaves. Retrieve-then-select keeps every answer valid by construction.
**Revisit.** A second "verify" call for low-confidence notes if budget allows.

### 2. 2026-11-22 03:35 · Commit: `44e434d` · Use WHO ICD API entity data (index terms, inclusions, exclusions)
**Decision.** Flatten the WHO ICD API v2 linearization entities for all 18,375 categories (`src/icd_details.jsonl`, fetched with `src/fetch_who.py`) into `src/coder/assets/codes.json.gz` (1.4 MB): title, ~98k index terms + inclusions, definition, coding note, exclusions resolved to codes, parent.
**Options.** Titles only (given); scrape the browser; API per entity; spreadsheet download.
**Evidence.** Titles miss clinician vocabulary: "HTN", "C diff colitis", "MT malaria" exist only as index terms. Exclusions carry a direct `linearizationReference`, so no crawling is needed. The fetch script reproduced 3 sampled entities byte-identically to the dump.
**Revisit.** Non-English WHO labels (API `Accept-Language`) as extra index terms for the multilingual slice.

### 3. 2026-11-22 03:37 · Commit: `44e434d` · Rule reader for the no-key path: find the clinician's diagnosis, drop negated/excluded mentions
**Decision.** Regex for `A:`/`Imp:`/`Dx`/`Diagnosis` and spoken forms ("this is…", "what you have is…"); drop clauses that are excluded, `?`-prefixed or negative; weight the rest of the note at 0.15.
**Evidence.** Dev error review: the dominant false positive is a mentioned-then-excluded condition (dev-002 `?malaria … mRDT NEG`, dev-022 "Malaria excluded"). Lexical-only dev score went 36.7 → 49.2 / 75 with section-aware weighting.
**Revisit.** Proper negation scope (NegEx-style) instead of clause heuristics.

### 4. 2026-11-22 03:40 · Commit: `44e434d` · Bug caught: `A` section marker matched the article "a"
**Decision.** `A:` requires a colon and capital A; the other markers stay case-insensitive.
**Evidence.** dev-006 extracted "week." as the diagnosis because "…about a week." matched `A\s`. After the fix, transcripts stopped producing junk segments.

### 5. 2026-11-22 03:42 · Commit: `44e434d` · Context weight 0.15 (not tuned further)
**Decision.** When a diagnosis statement is found, other note text counts at 0.15; otherwise 0.5.
**Evidence.** Sweep on dev: 0.05→50.4, 0.10→50.0, 0.15→50.0, 0.20→50.0. Differences are 1 note out of 60, i.e. noise; picked a middle value rather than the max to avoid fitting dev.
**Revisit.** Re-sweep on a larger labelled set.

### 6. 2026-11-22 03:43 · Commit: `44e434d` · Multilingual dense retrieval (multilingual-e5-small), vectors precomputed and shipped
**Decision.** Add `intfloat/multilingual-e5-small` on CPU, fused with lexical by reciprocal rank (weight 0.7). Ship the 15,912 code vectors (float16, 12 MB) instead of computing them at `docker compose build`.
**Options.** Lexical only; larger embedding model; OpenAI embeddings API at run time.
**Evidence.** Embedding all codes took 507 s on the dev laptop, which is too slow and risky for an unknown build timeout. No-key dev: 50.0 → 52.5. Synthetic B: 12.1 → 11.7 (top-3 up, top-1 flat; cross-lingual matching is weak at this model size). Query-side embedding adds ~0.3 s/note. An API embedding model would spend budget and fail with no key.
**Revisit.** Larger multilingual model if image size and build time allow; translate notes before dense search.

### 7. 2026-11-22 03:44 · Commit: `44e434d` · Provider/model choice under the $1 cap
**Decision.** OpenAI first (the path tested live), Anthropic `claude-haiku-5-5` as second provider. Models picked at start-up from a preference list filtered by `models.list()` (`gpt-5-mini`, `gpt-4.1-mini`, `gpt-5-nano`, `gpt-4o-mini`). `reasoning_effort=minimal`, JSON output. Own spend ceiling $0.80, worst-case cost reserved before each call.
**Options.** Larger models (Sonnet/Opus, GPT-5): input alone would exceed $1 for 300 notes at ~3k tokens/note.
**Evidence.** Prices (per 1M in/out): gpt-5-mini $0.25/$2.00, gpt-4.1-mini $0.40/$1.60, claude-haiku-5-5 $0.10/$0.50. Mock run with realistic token counts: ~$0.36 per 300 notes. A third-party page reports gpt-5-mini shutting down 2026-12-11, which may be before grading; hence run-time discovery instead of a fixed model id.
**Revisit.** Compare Haiku 5.5 vs gpt-5-mini on dev once both keys are available.

### 8. 2026-11-22 03:45 · Commit: `44e434d` · Two LLM calls per note: extract, then select
**Decision.** Call 1 turns the note (any language, any style) into an English primary diagnosis + search phrases; retrieval runs on those; call 2 picks up to 3 codes from ~40 candidates grouped by family, with sibling leaves (incl. `.Z`) always added.
**Evidence.** Mock run where extraction returns the gold title: gold is in the candidate list for 60/60 dev and 71/71 synthetic notes, so the select step is not starved. Siblings are added because the hardest decision on dev is specificity (`1F40.Z` vs `1F40.0`, `BA00.0` vs `BA00.Z`).
**Revisit.** Single-call variant if live runs show the extract call adds little.

### 9. 2026-11-22 03:46 · Commit: `44e434d` · Robustness over accuracy in the runner
**Decision.** Every prediction is flushed + fsynced as soon as it is ready; a per-note exception falls back to retrieval; a final sweep fills any missing id; after 45 min the LLM is skipped; 6 consecutive LLM failures disable the provider (covers a dead proxy or a refused budget).
**Evidence.** Brief: >10% missing = rejection, unfinished notes score 0. Dev no-key run: 60 notes in 10 s; with dense 29 s.

### 10. 2026-11-22 03:47 · Commit: `44e434d` · Bug caught: invalid fallback code `MG2Z`
**Decision.** Fallback answers are now `CA07.0`, `1A40.Z`, `QA0Z`, all checked to be valid MMS leaves.
**Evidence.** The first draft of the runner used `MG2Z` as a constant fallback. Checking it against the MMS file showed it does not exist, so every note hitting the fallback would have scored as an invalid code.

### 11. 2026-11-22 03:50 · Commit: `44e434d` · Exclude chapter 26 (traditional medicine) from candidates
**Decision.** Never propose chapter 26 codes.
**Evidence.** Many conventional diagnoses have a TM twin with near-identical index terms (`9A01.20` Hordeolum externum vs `SK6P` Stye disorder (TM2)). ICD-11 chapter 26 is supplementary and does not replace the conventional code.
**Revisit.** If the hidden set contains TM-coded encounters, allow chapter 26 only when the note uses TM pattern language.

### 12. 2026-11-22 03:51 · Commit: `44e434d` · Synthetic slice-B proxy: 71 notes, 20 chapters, 9 languages
**Decision.** Write `eval/synth_b.jsonl` (via `eval/make_synth.py`) with notes in en/es/fr/pt/de/sw/hi/ar/zh across the three styles. Gold codes were chosen first from the MMS list and the script refuses non-leaf/invalid gold.
**Options.** LLM-generated notes at scale (needs a key; same leakage concern); public datasets (none for ICD-11 MMS outpatient in these languages that I could use within the window).
**Evidence.** Dev covers ~28 code blocks, mostly chapters 01/12/13/18; it says nothing about other chapters or languages. Lexical-only on the synthetic set: English 18/25 top-1 vs non-English 14/46.
**Revisit.** The notes were written by the same tooling that built the system, so scores are optimistic. Hand-check by a clinician and add more chapters (19 perinatal, 20 developmental, 23 external causes are missing).

### 13. 2026-11-22 03:55 · Commit: `c5943e7` · Docker: python 3.10-slim, CPU torch, model baked in, offline at run time
**Decision.** Install torch 2.1.2 from the CPU wheel index, pin every package to the versions evaluated locally, download the e5 model during build, set `HF_HUB_OFFLINE=1`, run a smoke test during build, mount `./in` and `./out` by default.
**Evidence.** Run time has no network except the two model APIs. CUDA wheels would add ~2 GB for no benefit. The smoke test fails the build instead of failing on the grader's run.
**Revisit.** Docker is not installed on the dev machine, so the image has not been built locally. This is the top risk before submission.

### 14. 2026-11-22 04:05 · Commit: `44e434d` · First live LLM run: account out of credits, the fallback worked
**Observation.** The first keyed dev run got `429 insufficient_quota` on every call. The circuit breaker disabled the provider after 6 consecutive failures, and all 60 notes still got retrieval answers (52.5 / 75, 25 s total), with 10 calls wasted.
**Decision.** Keep failed calls charged at their reserved worst case (about $0.0016 each). That is conservative: phantom spend for 300 notes with flaky errors stays under ~$0.10, and the breaker caps it sooner.
**Revisit.** Real LLM-path numbers still need a funded key. Until then the README estimate rests on the no-key floor.

### 15. 2026-11-23 08:30 · Commit: `44e434d` · Inherited exclusions from parent blocks
**Decision.** Fetch the 750 code-less parent blocks (`src/fetch_blocks.py`) and add `excludes_inherited` to every code: the exclusions WHO shows as "Exclusions from above levels". Shown to the LLM only when `CODER_INHERIT_EXCL=1`.
**Options.** Leave exclusions per-code only (misses block-level rules for ~5.8k codes); crawl the Foundation (overkill).
**Evidence.** Codes with any inherited exclusion: 4,976 from code ancestors alone, 10,738 with blocks. The no-key path does not read exclusions, so dev/synth no-key scores are unchanged.
**Revisit.** Score with a funded key, then decide whether to switch it on by default.

### 16. 2026-11-23 08:40 · Commit: `44e434d` · Error study of the no-key path
**Observation.** Lexical-only baseline 50.0/75 dev, 12.1/25 synth. Dev top-1 misses: 24, of which 12 had gold in slots 2-3 and 8 were the right family with the wrong child. Synth: 29 of 39 misses were the wrong chapter, mostly non-English notes. Specific failure causes found: dose units ("500mg") matching the index term "MG" (myasthenia gravis); ".Z" terms only half-matching ("Gastritis, unspecified"); parent-category vocabulary ("Gout", "Asthma") never indexed because only leaves were; non-Latin scripts dropped by the tokenizer; no diagnosis markers in Swahili/Hindi/Arabic/Chinese.
**Decision.** Fix causes, not notes; measure every change on both sets and keep only changes that do not lower either.

### 17. 2026-11-23 08:50 · Commit: `44e434d` · Lexical fixes (each measured, lexical-only, dev / synth)
- Dose and unit tokens as stopwords (mg, ml, bd, tds, prn...; not "iv", which is a grade): 50.0 / 12.3. "iv" first broke dev-032 (Grade IV haemorrhoids) and was restored.
- Strip "unspecified", "NOS", "site unspecified", "without mention of ..." from index terms, so a .Z term reads as the bare family name: 50.8 / 12.4.
- "Other specified" (.Y) scores x0.85: 51.7 / 12.6 (flat from 0.6 to 0.9).
- Parent-category terms indexed and pointed at the family's .Z leaf: 52.5 / 12.6 (off: 51.7).
- "No complications" phrasing (EN/ES/FR/PT/DE) rewritten to "without complication", only inside the diagnosis line: 52.5 / 12.8. Applying it to the whole note, or to "uncomplicated", lost dev-001 and dev-041; dropped.
- Diagnosis markers for pt/de/it/sw/hi/ar/zh.
**Revisit.** With dense enabled, re-check each step; weights were tuned lexical-only.

### 18. 2026-11-23 09:00 · Commit: `44e434d` · Patient context: pregnancy and newborn
**Decision.** Detect pregnancy (multilingual cues, minus "not pregnant"/"?pregnant"/negative test) and newborn age. Pregnant: chapter 18 and QA4x x1.3. Not pregnant: chapter 18 x0.7. Not a newborn: chapter 19 (perinatal) x0.4.
**Evidence.** The detector agrees with the gold chapter on 130 of 131 notes (the miss, Swahili "mimba", was added). Dev 52.5 -> 53.3 (dev-059 cystitis in pregnancy fixed); synth unchanged. Demote 0.5/0.7/0.85 all score the same; 0.7 chosen as the safer value when the detector misses. Also removes "congenital malaria" for an adult (dev-001 with dense).
**Revisit.** Sex-specific chapters need a code-to-sex list WHO does not give in the title data.

### 19. 2026-11-23 09:05 · Commit: `44e434d` · Lay-phrase dictionary
**Decision.** ~25 colloquial phrases mapped to index-term wording (low sugar, high BP, fits, bilharzia, asthma attack, primigravida, booking visit, shingles...).
**Evidence.** Dev 53.3 -> 55.8 (dev-003, dev-012 fixed); synth unchanged. Caveat: several entries were prompted by dev misses, so part of this gain is fitted to dev and will be smaller on hidden notes.
**Revisit.** Build the list from a source independent of dev (e.g. a lay-health glossary).

### 20. 2026-11-23 09:15 · Commit: `44e434d` · WHO translated vocabulary and non-Latin tokens
**Decision.** Merge WHO labels in 14 languages into `terms_x` (ar, cs, de complete; es, fr, pt, ru, zh and others only ~1,600-3,500 codes so far, because the fetch stopped). Translated terms score x0.8 so English terms win ties. Tokenizer keeps non-Latin scripts: CJK as character bigrams, Arabic without the "al-" prefix.
**Evidence.** Synth 12.8 -> 14.4 with terms_x at weight 1.0, but dev 55.8 -> 55.0 (Czech/German words that look like English shifted two dev notes). Weight 0.8: dev 56.2, synth 14.4 (0.7 lost synth). Non-Latin tokens: dev 56.7, synth 15.3 (ar 1/3, zh 1/2 top-1, were 0). codes.json.gz 1.4 MB -> 5.4 MB; startup 16 s.
**Revisit.** Finish the es/fr/pt/zh/ru fetch (`python src/fetch_who.py --lang all` resumes) and rebuild; Hindi and Swahili have no WHO translation.

### 21. 2026-11-23 09:20 · Commit: `44e434d` · Top-3 composition left as is
**Decision.** Keep filling slots 2-3 from the ranking (usually siblings) instead of capping one family.
**Evidence.** Of the 12 dev notes with gold in slots 2-3, most were siblings of slot 1 (dev-019, 021, 040, 050, 054). A family cap would have lost them.

---

### 22. 2026-11-27 11:00 · Commit: `3376880` · Re-root the repo at the project folder
**Decision.** Delete the old `.git` (rooted one level up, where there was no compose file) and `git init` inside this folder, so a clean clone has `docker-compose.yml` at its root. The old root also tracked 24 MB of scratch files and `chat-log.txt`, which contained a WHO API secret; none of that is in the new history.
**Evidence.** The brief runs `docker compose run coder ...` from a clean clone; from the old root that command could not work. The WHO secret should still be rotated in the WHO portal because it sat in the old GitHub history.
**Revisit.** The earlier 3-commit history lives only on the old remote.

### 23. 2026-11-27 11:30 · Commit: `see git log` · Pin every dependency; first real Docker build
**Decision.** Pin exact versions (numpy 1.26.4, sentence-transformers 2.7.0, transformers 4.41.2, openai 1.109.1, anthropic 0.69.0 ...) compatible with torch 2.1.2 on python 3.10; add `.gitattributes` (LF) so Windows checkouts do not break the image.
**Evidence.** The image had never been built (#13). It now builds from the repo, the build-time smoke test passes, and `docker compose run coder /in/notes.jsonl /out/predictions.jsonl` writes 60/60 valid predictions: 56.2 / 75 with no key, 71.7 / 75 with a key.
**Revisit.** Re-run on a clean clone on the grader's 8 CPU / 16 GB shape; no-key dev run takes 28 s, keyed 65 s.

### 24. 2026-11-27 11:40 · Commit: `see git log` · Bug caught: `.env` is read by compose
**Observation.** A "no key" run still called OpenAI (171 calls, $0.07) because docker compose loads `.env` next to the compose file. The no-key number must be measured with `OPENAI_API_KEY= ANTHROPIC_API_KEY= GROQ_API_KEY= docker compose run ...`. `.env` is gitignored and excluded by `.dockerignore`, so it never ships.
