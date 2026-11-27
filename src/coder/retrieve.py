"""Hybrid candidate generation: lexical + dense, fused by reciprocal rank, expanded by family."""
import os
import threading

CONTEXT_ON = os.environ.get("CODER_CONTEXT", "1") != "0"
PREG_BOOST = float(os.environ.get("CODER_PREG_BOOST", "1.3"))
PREG_DEMOTE = float(os.environ.get("CODER_PREG_DEMOTE", "0.7"))
PERI_DEMOTE = float(os.environ.get("CODER_PERI_DEMOTE", "0.4"))
OTHER_SPECIFIED_W = float(os.environ.get("CODER_OTHER_W", "0.85"))


class Retriever:
    def __init__(self, book, lexical, dense=None, w_lex=1.0, w_dense=0.7):
        self.book = book
        self.lex = lexical
        self.dense = dense
        self.w_lex = w_lex
        self.w_dense = w_dense
        self._dense_lock = threading.Lock()

    def ranked(self, lex_queries, dense_queries=None, k=60, ctx=None):
        """Fused ranking of leaf codes. Both arguments are lists of (text, weight)."""
        scores = {}
        for rank, (c, _) in enumerate(self.lex.search(lex_queries, k=k)):
            scores[c] = scores.get(c, 0.0) + self.w_lex / (20 + rank)
        if self.dense is not None and dense_queries:
            with self._dense_lock:
                hits = self.dense.search(dense_queries, k=k)
            for rank, (c, _) in enumerate(hits):
                scores[c] = scores.get(c, 0.0) + self.w_dense / (20 + rank)
        by = self.book.by_code
        if ctx is not None and CONTEXT_ON:
            for c in scores:
                ch = by[c]["chapter"]
                if ch == "18":
                    scores[c] *= PREG_BOOST if ctx.get("pregnant") else PREG_DEMOTE
                elif ch == "19":
                    scores[c] *= 1.0 if ctx.get("newborn") else PERI_DEMOTE
                elif ctx.get("pregnant") and c.startswith("QA4"):  # supervision of pregnancy
                    scores[c] *= PREG_BOOST
        for c in scores:  # "Other specified X" is a last resort: right only when no sibling names the case
            if by[c]["residual"] and by[c]["title"].lower().startswith("other specified"):
                scores[c] *= OTHER_SPECIFIED_W
        return [c for c, _ in sorted(scores.items(), key=lambda x: -x[1]) if by[c]["chapter"] != "26"]

    def candidates(self, ranked, n_top=28, n_expand=10, cap=48):
        """Top codes plus the leaf siblings of the best families, grouped by family.

        Siblings matter because the hardest decision is specificity: the gold code is often the
        '.Z unspecified' or a specific child next to the code retrieval found first.
        """
        pool = list(dict.fromkeys(ranked[:n_top]))
        for c in ranked[:n_expand]:
            for s in self.book.siblings(c):
                if s not in pool and len(pool) < cap:
                    pool.append(s)
        # group: families in order of their best member's rank
        order, fam_of = {}, {}
        for i, c in enumerate(pool):
            fam = self.book.by_code[c]["parent"] or c
            fam_of[c] = fam
            order.setdefault(fam, i)
        return sorted(pool, key=lambda c: (order[fam_of[c]], c))
