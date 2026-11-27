"""Dictionary-style matcher over WHO titles, index terms and inclusions.

A code scores by its best-matching term. A term scores by the IDF mass of its tokens found in
the weighted query, scaled by how much of the term is covered, so a full match of a specific
term ("plasmodium falciparum malaria") beats a partial match of a long one.
"""
import math
import os
import re
from collections import defaultdict

from .text import tokens

CLEAN = os.environ.get("CODER_CLEAN_TERMS", "1") != "0"
XTERM_W = float(os.environ.get("CODER_XTERM_W", "0.8"))
USE_XTERMS = os.environ.get("CODER_XTERMS", "1") != "0"  # WHO translated terms, if shipped

_BRACKET = re.compile(r"^(.*?)\s*[-–—�]?\s*\[(.+)\]\s*$")


_RESIDUAL = re.compile(
    r"\b(?:of\s+)?unspecified(?:\s+(?:type|site|cause|origin|aetiology|etiology|organism|agent))?\b|"
    r"\b(?:site|type|cause|agent|organism)\s+unspecified\b|\bnot otherwise specified\b|\bNOS\b", re.I)
_WITHOUT_MENTION = re.compile(r"\bwithout (?:mention|evidence) of\b.*$", re.I)


def clean_term(t):
    """Drop words that say 'no detail given' so an unspecified code's term reads as the bare family
    name ('Gastritis, unspecified' -> 'Gastritis'). Otherwise the .Z code only half-matches a note
    that just says 'gastritis', and a specific sibling ('Alcoholic gastritis') wins. Also drops
    'without mention of X' tails, whose words would otherwise count as positive evidence."""
    t = _WITHOUT_MENTION.sub("", t)
    t = _RESIDUAL.sub("", t)
    return re.sub(r"[\s,;]+$", "", re.sub(r"\s{2,}", " ", t)).strip(" ,;-")


def split_term(t):
    """'HTN - [hypertension]' -> ['HTN', 'hypertension']."""
    m = _BRACKET.match(t)
    if m:
        return [x for x in (m.group(1).strip(" -–—"), m.group(2)) if x]
    return [t]


PARENT_TERMS = os.environ.get("CODER_PARENT_TERMS", "1") != "0"


def unspecified_leaf(book, code, depth=0):
    """The direct '.Z'/'Z' child of a family (following nested .Z groups), or None."""
    for k in book.children.get(code, []):
        if k.endswith("Z") and book.by_code[k]["residual"]:
            return k if book.is_leaf(k) else (unspecified_leaf(book, k, depth + 1) if depth < 3 else None)
    return None


class Lexical:
    def __init__(self, book, leaf_only=True):
        self.book = book
        self.term_tokens = []   # list[tuple[str,...]]
        self.term_code = []
        self.term_w = []        # translated WHO terms count slightly less, so English wins ties
        df = defaultdict(int)
        for r in book.rows:
            code = r["code"]
            if r["chapter"] == "26":  # traditional-medicine patterns: supplementary, never the claim code
                continue
            if leaf_only and not r["leaf"]:
                # A parent's vocabulary ("Gout", "Asthma attack") would otherwise be lost: point it at
                # the family's unspecified leaf, which is what a note naming only the family is coded as.
                code = unspecified_leaf(book, code) if PARENT_TERMS else None
                if code is None:
                    continue
            seen = set()
            extra = r.get("terms_x", []) if USE_XTERMS else []
            for ti, t in enumerate(list(r["terms"]) + extra):
                tw = 1.0 if ti < len(r["terms"]) else XTERM_W
                for part in split_term(t):
                    part = clean_term(part) if CLEAN else part
                    toks = tuple(dict.fromkeys(tokens(part)))
                    if not toks or toks in seen:
                        continue
                    seen.add(toks)
                    self.term_tokens.append(toks)
                    self.term_code.append(code)
                    self.term_w.append(tw)
                    for tok in toks:
                        df[tok] += 1
        n = len(self.term_tokens)
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self.inv = defaultdict(list)
        for i, toks in enumerate(self.term_tokens):
            for t in toks:
                self.inv[t].append(i)

    def search(self, weighted_texts, k=50):
        """weighted_texts: list of (text, weight). Returns [(code, score)] best first."""
        q = {}
        for text, w in weighted_texts:
            for t in tokens(text):
                if t in self.idf and w > q.get(t, 0):
                    q[t] = w
        if not q:
            return []
        cand = set()
        for t in q:
            if len(self.inv[t]) < 20000:
                cand.update(self.inv[t])
        best = {}
        for i in cand:
            toks = self.term_tokens[i]
            total = sum(self.idf[t] for t in toks)
            got = sum(self.idf[t] * q[t] for t in toks if t in q)
            if got <= 0:
                continue
            cover = sum(self.idf[t] for t in toks if t in q) / total
            s = got * cover * cover * self.term_w[i]
            if cover >= 0.999:
                s *= 1.25
            c = self.term_code[i]
            if s > best.get(c, 0):
                best[c] = s
        return sorted(best.items(), key=lambda x: -x[1])[:k]
