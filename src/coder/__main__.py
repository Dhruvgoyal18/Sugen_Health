"""Entry point: python -m coder /in/notes.jsonl /out/predictions.jsonl

Guarantees, in order of priority:
1. every input id gets exactly one line with 3 valid MMS codes (a final sweep fills any gap);
2. each prediction is flushed to disk as soon as it is ready, so a hard kill keeps finished work;
3. after CODER_SOFT_DEADLINE_S (default 45 min) remaining notes skip the LLM and use retrieval only.
"""
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

T0 = time.time()
# Last-resort answer if even retrieval is unavailable (all valid MMS leaves).
FALLBACK = ["CA07.0", "1A40.Z", "QA0Z"]


def log(msg):
    print(f"[{time.time() - T0:7.1f}s] {msg}", file=sys.stderr, flush=True)


def read_notes(path):
    notes = []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                log(f"input line {n}: not JSON, skipped")
                continue
            if not isinstance(r, dict) or r.get("id") is None:
                log(f"input line {n}: no id, skipped")
                continue
            notes.append({"id": r["id"], "text": str(r.get("text") or "")})
    return notes


def main(argv):
    if len(argv) != 2:
        print("usage: python -m coder <notes.jsonl> <predictions.jsonl>", file=sys.stderr)
        return 2
    inp, outp = argv
    os.makedirs(os.path.dirname(os.path.abspath(outp)) or ".", exist_ok=True)
    notes = read_notes(inp)
    log(f"{len(notes)} notes")

    # Open the output first: even if model loading dies, the sweep below can still write.
    out = open(outp, "w", encoding="utf-8")
    done = set()
    wlock = threading.Lock()

    def write(nid, codes):
        with wlock:
            if nid in done:
                return
            out.write(json.dumps({"id": nid, "codes": codes}, ensure_ascii=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
            done.add(nid)

    coder = None
    try:
        from .codes import CodeBook
        from .dense import Dense
        from .lexical import Lexical
        from .llm import make_provider
        from .pipeline import Coder
        from .retrieve import Retriever

        book = CodeBook()
        lex = Lexical(book)
        dense = Dense.load(log) if os.environ.get("CODER_DENSE", "1") != "0" else None
        provider, budget = make_provider(log)
        coder = Coder(book, Retriever(book, lex, dense), provider, log)
        log("ready")

        soft = float(os.environ.get("CODER_SOFT_DEADLINE_S", 45 * 60))
        workers = int(os.environ.get("CODER_WORKERS", getattr(provider, "workers", 8) if provider else 4))
        counter = {"n": 0, "llm": 0}

        def work(note):
            use_llm = provider is not None and (time.time() - T0) < soft
            try:
                codes, info = coder.code(note["text"], use_llm=use_llm)
            except Exception as e:  # one bad note must not sink the run
                log(f"{note['id']}: error {type(e).__name__}: {e}; retrieval fallback")
                codes, info = coder.code(note["text"], use_llm=False)[0], {"path": "fallback"}
            write(note["id"], codes)
            with wlock:
                counter["n"] += 1
                counter["llm"] += info.get("path") == "llm"
                if counter["n"] % 25 == 0 or counter["n"] == len(notes):
                    spent = f", spent ${budget.spent:.3f} in {budget.calls} calls" if provider else ""
                    log(f"{counter['n']}/{len(notes)} done ({counter['llm']} via LLM{spent})")
            for k in ("err_extract", "err_select"):
                if k in info:
                    log(f"{note['id']}: {k}: {info[k]}")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(work, n) for n in notes]
            for f in as_completed(futs):
                f.result()
    except Exception as e:
        log(f"fatal during run: {type(e).__name__}: {e}")
    finally:
        # Final sweep: any id without a line gets a retrieval-only (or constant) answer.
        missing = [n for n in notes if n["id"] not in done]
        for n in missing:
            codes = None
            if coder is not None:
                try:
                    codes = coder.code(n["text"], use_llm=False)[0]
                except Exception:
                    codes = None
            write(n["id"], codes or FALLBACK)
        if missing:
            log(f"sweep filled {len(missing)} notes")
        out.close()
        log(f"wrote {len(done)} predictions to {outp}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
