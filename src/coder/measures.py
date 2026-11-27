"""Measurements in the note -> clinical facts -> code refinements.

Two uses, both language-agnostic and independent of any single dev note:
  facts(text)        short "Derived:" strings shown to the LLM selector
  adjust(text, code) when the chosen code is the *unspecified* member of a family whose subtype is
                     decided by a number (BP, BMI, glucose), return the specific code instead.

Rules only ever narrow a family the pipeline already picked; they never invent a diagnosis from a
number alone (a high BP reading does not by itself make the visit a hypertension visit).
Thresholds: WHO/ISH hypertension 140/90 mmHg, WHO BMI 25/30, WHO fasting glucose 6.1 / 7.0 mmol/L.
"""
import re

# --- extraction -----------------------------------------------------------------------------
_BP = re.compile(r"(?<![\d/.])(\d{2,3})\s*/\s*(\d{2,3})(?![\d/])\s*(?:mm\s?hg)?", re.I)
_BMI = re.compile(r"\bBMI\b[^0-9]{0,25}(\d{2}(?:\.\d+)?)", re.I)
_WT = re.compile(r"\b(?:weight|wt|weighs?|weighing)\b[^0-9]{0,15}(\d{2,3}(?:\.\d+)?)\s*(kg|kilos?|kilograms?|lbs?|pounds?)?|"
                 r"\b(\d{2,3}(?:\.\d+)?)\s*(?:kg|kilos|kilograms)\b", re.I)
_HT = re.compile(r"\b(?:height|ht)\b[^0-9]{0,15}(\d(?:\.\d{1,2})?|\d{3})\s*(m|cm|metres?|meters?)?|"
                 r"\b(1\.\d{1,2})\s*(?:m|metres?|meters?)\b|\b(1\d{2})\s*cm\b", re.I)
_FASTING = re.compile(r"(?:\bFBS\b|\bFBG\b|\bFPG\b|\bFBGL\b|fasting\s+(?:blood\s+)?(?:glucose|sugar|plasma\s+glucose))"
                      r"[^0-9]{0,20}(\d{1,3}(?:\.\d+)?)\s*(mmol|mg)?", re.I)
_RANDOM = re.compile(r"(?:\bRBS\b|\bRBG\b|\bCBG\b|\bGlucose\b|\bblood\s+sugar\b|\bBS\b)[^0-9]{0,20}(\d{1,3}(?:\.\d+)?)\s*(mmol|mg)?", re.I)
_OGTT = re.compile(r"(?:\bOGTT\b|2\s*-?\s*h(?:ou)?r?\w*\s+(?:post[- ]?(?:load|glucose)|glucose))[^0-9]{0,25}(\d{1,3}(?:\.\d+)?)\s*(mmol|mg)?", re.I)
_HBA1C = re.compile(r"\bHb\s?A1c\b[^0-9]{0,15}(\d{1,2}(?:\.\d+)?)\s*(%|mmol)?", re.I)
_AGE = re.compile(r"\b(\d{1,3})\s*(?:-?\s*(?:year|yr)s?(?:\s*-?\s*old)?|y/?o|yo)\b|^\s*(\d{1,3})\s*[MF]\b|\b(\d{1,3})\s*[MF]\b", re.I | re.M)
_CHILD = re.compile(r"\b(child|boy|girl|paediatric|pediatric|adolescent|infant|toddler|school(?:boy|girl)?|niño|niña|enfant|criança|儿童)\b", re.I)
_NO_DM = re.compile(r"\b(?:not|no|non|nil|without|denies|ruled out)[\s-]+(?:a\s+)?(?:known\s+)?(?:diabet\w*|DM|T2DM|T1DM)", re.I)
_DM = re.compile(r"\b(?:diabet\w*|T[12]DM|DM2?|NIDDM|IDDM|metformin|glibenclamide|glimepiride|gliclazide|insulin|sulphonylurea|sulfonylurea|"
                 r"diabetes|diabète|diabetes mellitus|糖尿病)\b", re.I)
_COMA = re.compile(r"\b(?:coma|comatose|unresponsive|unconscious|GCS\s*(?:[3-8])\b)\b", re.I)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def blood_pressure(text):
    """Mean of plausible readings (systolic 70-300, diastolic 40-200, systolic > diastolic), else None."""
    vals = [(int(a), int(b)) for a, b in _BP.findall(text)]
    vals = [(s, d) for s, d in vals if 70 <= s <= 300 and 40 <= d <= 200 and s > d + 10]
    if not vals:
        return None
    return round(sum(s for s, _ in vals) / len(vals)), round(sum(d for _, d in vals) / len(vals))


def bmi(text):
    m = _BMI.search(text)
    if m:
        v = _f(m.group(1))
        if v and 10 <= v <= 80:
            return v
    w = h = None
    for m in _WT.finditer(text):
        v = _f(m.group(1) or m.group(3))
        unit = (m.group(2) or "").lower()
        if v is None:
            continue
        w = v * 0.4536 if unit.startswith(("lb", "pound")) else v
        break
    for m in _HT.finditer(text):
        raw = m.group(1) or m.group(3) or m.group(4)
        v = _f(raw)
        if v is None:
            continue
        unit = (m.group(2) or "").lower()
        h = v / 100 if (unit == "cm" or v >= 100) else v
        break
    if w and h and 0.5 <= h <= 2.5 and 3 <= w <= 300:
        return round(w / (h * h), 1)
    return None


def _glucose_mmol(pattern, text):
    m = pattern.search(text)
    if not m:
        return None
    v = _f(m.group(1))
    if v is None:
        return None
    unit = (m.group(2) or "").lower()
    if unit == "mg" or (not unit and v > 33):  # mg/dL
        v /= 18.0
    return round(v, 1) if 0.5 <= v <= 60 else None


def age_years(text):
    m = _AGE.search(text)
    if m:
        v = _f(m.group(1) or m.group(2) or m.group(3))
        if v is not None and v <= 110:
            return v
    return None


def is_child(text):
    a = age_years(text)
    return (a < 18) if a is not None else bool(_CHILD.search(text))


def has_diabetes(text):
    return bool(_DM.search(text)) and not _NO_DM.search(text)


# --- facts for the LLM -------------------------------------------------------------------------
def facts(text):
    out = []
    bp = blood_pressure(text)
    if bp:
        s, d = bp
        kind = ("combined systolic and diastolic" if s >= 140 and d >= 90 else "isolated systolic" if s >= 140
                else "isolated diastolic" if d >= 90 else "normal")
        out.append(f"mean BP {s}/{d} mmHg = {kind}" + (" hypertension range" if kind != "normal" else " range"))
    b = bmi(text)
    if b:
        band = ("obesity" if b >= 30 else "overweight" if b >= 25 else "underweight" if b < 18.5 else "normal weight")
        out.append(f"BMI {b} = {band} (adult cut-offs)" if not is_child(text) else f"BMI {b} (child: use age-based charts)")
    fg = _glucose_mmol(_FASTING, text)
    if fg:
        band = "diabetic range" if fg >= 7.0 else "impaired fasting glucose range, below diabetic" if fg >= 6.1 else "normal"
        out.append(f"fasting glucose {fg} mmol/L = {band}")
    rg = _glucose_mmol(_RANDOM, text)
    if rg and rg < 3.9:
        out.append(f"glucose {rg} mmol/L = hypoglycaemia")
    elif rg and rg >= 11.1:
        out.append(f"random glucose {rg} mmol/L = diabetic range")
    return out


# --- code refinement ---------------------------------------------------------------------------
def adjust(text, code):
    """Return a more specific code than `code` when a measurement decides it, else None."""
    # hypertension: unspecified -> subtype by BP pattern
    if code in ("BA00", "BA00.Z"):
        bp = blood_pressure(text)
        if bp:
            s, d = bp
            if s >= 140 and d >= 90:
                return "BA00.0"
            if s >= 140 and d < 90:
                return "BA00.2"
            if d >= 90 and s < 140:
                return "BA00.1"
    # obesity / overweight: unspecified -> adult vs child by BMI and age
    if code in ("5B81", "5B81.0", "5B81.Z", "5B81.01", "5B81.00"):
        b = bmi(text)
        if b and b >= 30 and code != "5B81.1":
            return "5B81.00" if is_child(text) else "5B81.01"
    if code in ("5B80", "5B80.0", "5B80.0Z"):
        b = bmi(text)
        if b and 25 <= b < 30:
            return "5B80.00" if is_child(text) else "5B80.01"
    # intermediate hyperglycaemia: unspecified -> fasting vs post-load
    if code in ("5A40", "5A40.Z"):
        fg = _glucose_mmol(_FASTING, text)
        if fg and 6.1 <= fg < 7.0:
            return "5A40.0"
        og = _glucose_mmol(_OGTT, text)
        if og and 7.8 <= og < 11.1:
            return "5A40.1"
    # hypoglycaemia: in a known diabetic it is the diabetes-context code, not the non-diabetic one
    if code in ("5A41", "5A21", "5A21.Z", "5A21.0", "5A21.1"):
        if has_diabetes(text):
            return "5A21.1" if _COMA.search(text) else "5A21.0"
    return None
