"""The code book: every scoring category plus the WHO vocabulary attached to it."""
import gzip
import json
import os
from collections import defaultdict

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


class CodeBook:
    def __init__(self, path=None):
        path = path or os.path.join(ASSETS, "codes.json.gz")
        with gzip.open(path, "rt", encoding="utf-8") as f:
            rows = json.load(f)
        self.rows = rows
        self.by_code = {r["code"]: r for r in rows}
        self.valid = set(self.by_code)
        self.leaves = [r["code"] for r in rows if r["leaf"]]
        self.children = defaultdict(list)
        for r in rows:
            if r["parent"]:
                self.children[r["parent"]].append(r["code"])

    def title(self, code):
        r = self.by_code.get(code)
        return r["title"] if r else ""

    def is_leaf(self, code):
        r = self.by_code.get(code)
        return bool(r and r["leaf"])

    def siblings(self, code):
        """Leaf codes sharing this code's parent (including the code itself)."""
        r = self.by_code.get(code)
        if not r or not r["parent"]:
            return [code]
        return [c for c in self.children[r["parent"]] if self.is_leaf(c)]

    def leaf_descendants(self, code, limit=40):
        out, stack = [], [code]
        while stack and len(out) < limit:
            c = stack.pop()
            if self.is_leaf(c):
                out.append(c)
            else:
                stack.extend(reversed(self.children.get(c, [])))
        return out

    def best_leaf(self, code):
        """Map a non-leaf code to its unspecified (.Z / residual) leaf, else first leaf child."""
        if self.is_leaf(code):
            return code
        kids = self.leaf_descendants(code)
        for k in kids:
            if self.by_code[k]["residual"] and k.endswith("Z"):
                return k
        return kids[0] if kids else code

    def norm(self, code):
        """Normalise a model-written code the way score.py does, then validate it."""
        if not isinstance(code, str):
            return None
        c = code.strip().upper().split("&")[0].split("/")[0].strip().rstrip(".")
        return c if c in self.valid else None
