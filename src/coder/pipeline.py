"""Per-note coding: rules -> (LLM extract) -> hybrid retrieval -> (LLM select) -> validate.

Every step after the rules is optional; whatever fails, the note still gets three valid codes.
"""
from .llm import LLMError
import os

from . import measures
from .prompts import EXTRACT_SYSTEM, REFINE_SYSTEM, SELECT_SYSTEM, candidate_block, refine_user, select_user
from .text import context_text, diagnosis_segments, expand_abbrev, normalise_qualifiers, patient_context

MAX_NOTE_CHARS = 6000
REFINE = os.environ.get("CODER_REFINE", "1") != "0"
REFINE_CAP = 30


class Coder:
    def __init__(self, book, retriever, provider=None, log=print):
        self.book = book
        self.ret = retriever
        self.llm = provider
        self.log = log
        self.default = [c for c in ("CA07.0", "1A40.Z", "QA0Z") if c in book.valid] or [book.leaves[0]]

    # -- query building -------------------------------------------------------------------
    def rule_queries(self, text):
        # "no complications" counts as a qualifier only inside the diagnosis statement itself
        segs = diagnosis_segments(normalise_qualifiers(text))
        cw = 0.15 if segs else 0.5
        lex = [(s, 1.0) for s in segs]
        lex.append((expand_abbrev(" ".join(segs)), 1.0))
        lex.append((context_text(text), cw))
        lex.append((expand_abbrev(text), cw))
        dense = [(s, 1.0) for s in segs[:3]] or [(text[:500], 0.9)]
        return segs, lex, dense

    def llm_queries(self, ext):
        lex, dense = [], []
        prim = str(ext.get("primary") or "").strip()
        if prim:
            lex.append((prim, 1.0))
            lex.append((expand_abbrev(prim), 1.0))
            dense.append((prim, 1.0))
        for q in (ext.get("queries") or [])[:6]:
            q = str(q).strip()
            if q:
                lex.append((q, 0.9))
                dense.append((q, 0.95))
        for s in (ext.get("secondary") or [])[:3]:
            s = str(s).strip()
            if s:
                lex.append((s, 0.3))
        return lex, dense

    # -- main -----------------------------------------------------------------------------
    def finish(self, codes, ranked):
        pool = []
        for c in list(codes) + list(ranked[:40]) + self.default:
            c = self.book.norm(c)
            if not c:
                continue
            c = self.book.best_leaf(c)
            if c not in pool:
                pool.append(c)
        return self.hedge(pool)[:3]

    def _unspecified(self, c):
        r = self.book.by_code[c]
        return bool(r["residual"] and c.endswith("Z"))

    def hedge(self, pool):
        """Slot 2 covers the other side of the specificity decision for slot 1.

        First pick unspecified (.Z) -> second is the best specific sibling; first pick specific ->
        second is the family's unspecified sibling. Leaves the order alone when slot 2 already
        does that job, or when the family has no such sibling.
        """
        if len(pool) < 2:
            return pool
        first = pool[0]
        sibs = set(self.book.siblings(first)) - {first}
        if not sibs:
            return pool
        if self._unspecified(first):
            want = [c for c in pool[1:] if c in sibs and not self.book.by_code[c]["residual"]]
            if not want:  # nothing ranked: any specific sibling, in WHO order
                want = [c for c in self.book.siblings(first) if c != first and not self.book.by_code[c]["residual"]]
        else:
            if self.book.by_code[first]["residual"]:  # "other specified": no hedge
                return pool
            want = [c for c in pool[1:] if c in sibs and self._unspecified(c)]
            if not want:
                want = [c for c in self.book.siblings(first) if self._unspecified(c)]
        if not want:
            return pool
        if pool[1] in want:  # slot 2 already covers the other side
            return pool
        partner = want[0]
        return [first, partner] + [c for c in pool[1:] if c != partner]

    def family(self, code):
        """Leaf subcodes of the picked code's family: its siblings, or its own children if it has any."""
        sib = self.book.siblings(code)
        if len(sib) < 2:
            parent = self.book.by_code[code]["parent"]
            sib = self.book.leaf_descendants(parent, limit=REFINE_CAP) if parent else sib
        return sib[:REFINE_CAP], self.book.by_code[code]["parent"]

    def refine(self, text, ext, picked, info):
        """Second pass: re-choose among the first pick's family with full definitions and notes."""
        fam, parent = self.family(self.book.best_leaf(self.book.norm(picked[0]) or picked[0]))
        if len(fam) < 2:
            return picked
        try:
            sel = self.llm.json_call(
                REFINE_SYSTEM,
                refine_user(text, ext, self.book.title(parent) if parent else "",
                            candidate_block(self.book, fam, def_chars=300, note_chars=300),
                            measures.facts(text)),
                max_out=300)
        except LLMError as e:
            info["err_refine"] = str(e)
            return picked
        new = [c for c in (sel.get("codes") or []) if isinstance(c, str) and self.book.norm(c) in fam]
        if not new:
            return picked
        info["path"] = "llm+refine"
        info["refined_from"] = picked[0]
        return new[:3] + [c for c in picked if c not in new]

    def code(self, text, use_llm=True):
        """Returns (codes, info dict)."""
        info = {"path": "rules"}
        text = (text or "")[:MAX_NOTE_CHARS]
        segs, lex_q, dense_q = self.rule_queries(text)
        ext = None
        if use_llm and self.llm is not None:
            try:
                ext = self.llm.json_call(EXTRACT_SYSTEM, f"NOTE:\n{text}", max_out=700)
                info["path"] = "llm-extract"
            except LLMError as e:
                info["err_extract"] = str(e)
        if ext:
            l2, d2 = self.llm_queries(ext)
            # rule-found segments keep some weight: they are the clinician's own words
            lex_q = l2 + [(s, 0.7) for s in segs] + [(q, w * 0.5) for q, w in lex_q[len(segs):]]
            dense_q = d2 + [(s, 0.8) for s in segs[:2]]
        ctx = patient_context(text)
        info["ctx"] = ctx
        ranked = self.ret.ranked(lex_q, dense_q, ctx=ctx)
        if not ranked:
            ranked = self.ret.ranked([(context_text(text), 1.0)], [(text[:500], 1.0)], ctx=ctx)
        picked = []
        facts = measures.facts(text)
        if ext is not None:
            cands = self.ret.candidates(ranked)
            try:
                sel = self.llm.json_call(SELECT_SYSTEM,
                                         select_user(text, ext, candidate_block(self.book, cands), facts),
                                         max_out=500)
                picked = [c for c in (sel.get("codes") or []) if isinstance(c, str)][:3]
                info["path"] = "llm"
            except LLMError as e:
                info["err_select"] = str(e)
        if picked and REFINE:
            picked = self.refine(text, ext, picked, info)
        lead = picked[0] if picked else (ranked[0] if ranked else None)
        lead = self.book.norm(lead) if lead else None
        over = measures.adjust(text, lead) if lead else None
        if over and over in self.book.valid and over != lead:  # a measurement decides the subtype
            info["measure_rule"] = f"{lead}->{over}"
            picked = [over] + [c for c in picked if c != over]
        info["primary"] = (ext or {}).get("primary")
        return self.finish(picked, ranked), info
