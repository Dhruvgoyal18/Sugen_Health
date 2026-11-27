"""Prompts. Kept short: the budget is ~0.3 cents per note across both calls."""

import os

INHERIT_EXCL = os.environ.get("CODER_INHERIT_EXCL", "0") == "1"
SHOW_DEFS = os.environ.get("CODER_DEFS", "1") != "0"

EXTRACT_SYSTEM = """You read outpatient consultation notes and identify what the visit must be coded as for an ICD-11 insurance claim. Notes may be in any language and may be typed SOAP notes full of abbreviations, one-line notes, or doctor-patient transcripts.

Rules:
- Code the clinician's final or working diagnosis for THIS visit: the main reason for the encounter.
- Ignore conditions that were suspected and then excluded (e.g. "?malaria ... mRDT negative", "ruled out"), symptoms the patient denies, and stable background conditions that are not why the patient came.
- If no diagnosis is stated, use the main problem or symptom, or the encounter reason (e.g. routine antenatal visit, follow-up, screening).
- Translate to standard English medical terminology.

Return only a JSON object:
{"language": "<ISO 639-1>",
 "primary": "<primary diagnosis in standard English, with every qualifier the note supports: organism, site, laterality, acuity, severity, stage, type, cause, complications, pregnancy or age context>",
 "secondary": ["<other active diagnosis managed this visit>", ...],
 "queries": ["<3 to 6 short English phrases as they might appear in ICD-11 titles or index terms for the primary diagnosis: formal name, common synonyms, the more general family>"]}"""

SELECT_SYSTEM = """You are an expert ICD-11 (MMS) clinical coder. Choose codes ONLY from the candidate list given.

Rules:
1. Code the primary reason for this visit (the clinician's final diagnosis). Never code a condition that was ruled out or only suspected and then excluded.
2. Pick the most specific candidate the note actually supports. Do not choose a broader code when a candidate child fits the documented details.
3. If the note does not give the detail that separates the specific codes of a family (organism, type, site, severity...), choose that family's "unspecified" code (code ending in Z). Do not invent details. Use "other specified" (ending in Y) only when the note names a variant that has no code of its own.
4. Respect "excl" hints: an excluded condition is coded elsewhere.
5. Conditions in pregnancy, childbirth or the puerperium belong to the pregnancy chapter (codes starting JA/JB) when such a candidate fits; routine supervision of pregnancy uses QA4x codes.

Return only a JSON object: {"codes": ["<best>", "<second>", "<third>"]}
Up to 3 distinct codes from the list, best first. Use the 2nd and 3rd slots for the most likely alternatives (the sibling you nearly chose, or a competing diagnosis)."""


def _clip(s, n):
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def candidate_block(book, codes, max_terms=4, def_chars=140, note_chars=100):
    """One line per candidate. def_chars/note_chars=0 drops the WHO definition / coding note."""
    lines = []
    for c in codes:
        r = book.by_code[c]
        extra = [t for t in r["terms"][1:] if len(t) < 70][:max_terms]
        line = f"{c} | {r['title']}"
        if extra:
            line += " | aka: " + "; ".join(extra)
        if SHOW_DEFS and def_chars and r.get("definition"):
            line += " | def: " + _clip(r["definition"], def_chars)
        if SHOW_DEFS and note_chars and r.get("note"):
            line += " | note: " + _clip(r["note"], note_chars)
        excl = list(r["excludes"])
        if INHERIT_EXCL:  # WHO "exclusions from above levels"; off by default until scored with the LLM
            excl += [x for x in r.get("excludes_inherited", []) if x not in excl]
        if excl:
            ex = [f"{book.title(x)} ({x})" for x in excl[:2]]
            line += " | excl: " + "; ".join(ex)
        lines.append(line)
    return "\n".join(lines)


REFINE_SYSTEM = """You are an expert ICD-11 (MMS) clinical coder doing a second, detail-level pass. A first pass already chose the diagnosis family; now choose the single best code among that family's subcodes, using each code's WHO definition and coding note.

Rules:
1. Pick the subcode whose definition and note the clinical note actually supports (organism, type, site, severity, laterality, stage, cause...).
2. If the note does not give the detail that separates the subcodes, choose the family's "unspecified" code (ending in Z). Do not invent details. Use "other specified" (ending in Y) only when the note names a variant that has no code of its own.
3. Respect "excl" hints and the coding notes.
4. Choose only from the list.

Return only a JSON object: {"codes": ["<best>", "<second>", "<third>"]}
Up to 3 distinct codes from the list, best first."""


def refine_user(note, extract, family_title, cand_text, facts=None):
    head = f"First-pass family: {family_title}\n\n" if family_title else ""
    return select_user(note, extract, cand_text, facts).replace(
        "CANDIDATES (code | title | other index terms | definition | coding note | exclusions):",
        head + "SUBCODES (code | title | other index terms | definition | coding note | exclusions):")


def select_user(note, extract, cand_text, facts=None):
    summary = ""
    if extract:
        summary = f"Coder's reading of the note: primary = {extract.get('primary', '')}"
        sec = extract.get("secondary") or []
        if sec:
            summary += f"; secondary = {', '.join(map(str, sec[:4]))}"
        summary += "\n\n"
    return f"NOTE:\n{note}\n\n{summary}CANDIDATES (code | title | other index terms | definition | coding note | exclusions):\n{cand_text}"
