"""Multilingual dense retrieval over leaf codes (intfloat/multilingual-e5-small, CPU).

Code-side vectors are pre-computed once (`python -m coder.dense build`) and shipped as
assets/emb_e5s.npy (float16), because embedding 16k codes takes ~15 min on a laptop CPU.
At run time only the note-side queries are embedded. The model weights are baked into the
Docker image at build time; with HF_HUB_OFFLINE=1 nothing is downloaded at run time.
If torch / the model / the vectors are missing, `Dense.load()` returns None and the system
runs lexical-only rather than failing.
"""
import os
import sys
import time

import numpy as np

from .codes import ASSETS, CodeBook

MODEL = os.environ.get("CODER_EMBED_MODEL", "intfloat/multilingual-e5-small")
EMB_PATH = os.path.join(ASSETS, "emb_e5s.npy")
IDS_PATH = os.path.join(ASSETS, "emb_e5s.codes.txt")


def doc_text(r):
    return "passage: " + r["title"] + ". " + "; ".join(r["terms"][1:6])


class Dense:
    def __init__(self, model, codes, mat):
        self.model = model
        self.codes = codes
        self.mat = mat.astype(np.float32)

    @classmethod
    def load(cls, log=print):
        try:
            if not os.path.exists(EMB_PATH):
                log("dense: no code vectors shipped, lexical only")
                return None
            from sentence_transformers import SentenceTransformer
            t = time.time()
            model = SentenceTransformer(MODEL, device="cpu")
            with open(IDS_PATH, encoding="utf-8") as f:
                codes = [l.strip() for l in f if l.strip()]
            mat = np.load(EMB_PATH)
            log(f"dense: loaded {MODEL} and {mat.shape[0]} vectors in {time.time() - t:.1f}s")
            return cls(model, codes, mat)
        except Exception as e:  # never fatal
            log(f"dense: unavailable ({type(e).__name__}: {e}), lexical only")
            return None

    def search(self, queries, k=50):
        """queries: list of (text, weight). Weighted max of cosine scores per code."""
        queries = [(q, w) for q, w in queries if q and q.strip()]
        if not queries:
            return []
        vecs = self.model.encode(["query: " + q[:500] for q, _ in queries], normalize_embeddings=True,
                                 batch_size=16, show_progress_bar=False)
        sims = self.mat @ vecs.T.astype(np.float32)
        w = np.array([w for _, w in queries], dtype=np.float32)
        score = (sims * w).max(axis=1)
        idx = np.argpartition(-score, min(k, len(score) - 1))[:k]
        idx = idx[np.argsort(-score[idx])]
        return [(self.codes[i], float(score[i])) for i in idx]


def build():
    from sentence_transformers import SentenceTransformer
    book = CodeBook()
    rows = [r for r in book.rows if r["leaf"]]
    model = SentenceTransformer(MODEL, device="cpu")
    t = time.time()
    mat = model.encode([doc_text(r) for r in rows], batch_size=64, normalize_embeddings=True,
                       show_progress_bar=True)
    np.save(EMB_PATH, mat.astype(np.float16))
    with open(IDS_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(r["code"] for r in rows))
    print(f"embedded {len(rows)} codes in {time.time() - t:.0f}s -> {EMB_PATH}")


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "build":
    build()
