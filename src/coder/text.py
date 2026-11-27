"""Text normalisation and the rule-based note reader used by the no-key path.

The rules here find the clinician's own diagnosis statement (A:, Imp:, Dx, "this is ...")
and drop ruled-out or negated mentions, because the dev notes show the main false-positive
source is a condition that is mentioned and then excluded ("?malaria ... mRDT NEG").
"""
import os
import re
import unicodedata

STOP = set("""
a an and are as at be been but by for from had has have he her his i if in into is it its
me my no not of on or our she so than that the their them then there these they this to
was we were what when which who will with you your yo yr yrs x
patient doctor today now also very some any more most other
de la le les des du et en el los las y por para con un una del al o em do da dos das um uma
""".split())
# Dosing, units and prescription shorthand. They appear in almost every plan line ("500mg BD x5/7") and
# otherwise match short index terms: "mg" is an index term of myasthenia gravis.
STOP |= set("""
mg mcg ug ml kg cm mm iu od bd bid tds tid qds qid prn stat po nocte mane tab tabs cap caps
hrs hr wk wks min mins sec daily dose doses
""".split())

# Clinical shorthand -> expansion. Keys are lower-case tokens; entries whose key is ambiguous
# as an ordinary word are only expanded when written in upper case in the note (see CASED).
ABBREV = {
    "urti": "upper respiratory tract infection", "uri": "upper respiratory infection",
    "lrti": "lower respiratory tract infection", "uti": "urinary tract infection",
    "htn": "hypertension", "dm": "diabetes mellitus", "dm2": "type 2 diabetes mellitus",
    "t2dm": "type 2 diabetes mellitus", "t1dm": "type 1 diabetes mellitus",
    "copd": "chronic obstructive pulmonary disease", "gord": "gastro-oesophageal reflux disease",
    "gerd": "gastro-oesophageal reflux disease", "pud": "peptic ulcer disease",
    "pid": "pelvic inflammatory disease", "bph": "benign prostatic hyperplasia",
    "ibs": "irritable bowel syndrome", "ckd": "chronic kidney disease", "aki": "acute kidney injury",
    "ccf": "congestive heart failure", "chf": "congestive heart failure", "hf": "heart failure",
    "dvt": "deep vein thrombosis", "ptb": "pulmonary tuberculosis", "tb": "tuberculosis",
    "hiv": "human immunodeficiency virus hiv disease", "std": "sexually transmitted disease",
    "sti": "sexually transmitted infection", "uncx": "uncomplicated", "gbs": "guillain barre",
    "bppv": "benign paroxysmal positional vertigo", "adhd": "attention deficit hyperactivity disorder",
    "ptsd": "post traumatic stress disorder", "ocd": "obsessive compulsive disorder",
    "gad": "generalised anxiety disorder", "mdd": "major depressive disorder",
    "ihd": "ischaemic heart disease", "cad": "coronary artery disease", "cva": "stroke cerebrovascular",
    "tia": "transient ischaemic attack", "nstemi": "non st elevation myocardial infarction",
    "stemi": "st elevation myocardial infarction", "acs": "acute coronary syndrome",
    "osa": "obstructive sleep apnoea", "pcos": "polycystic ovary syndrome", "ida": "iron deficiency anaemia",
    "scd": "sickle cell disease", "sle": "systemic lupus erythematosus", "uc": "ulcerative colitis",
    "bv": "bacterial vaginosis", "vvc": "vulvovaginal candidiasis", "lbp": "low back pain",
    "aom": "acute otitis media", "ome": "otitis media with effusion", "om": "otitis media",
    "gdm": "gestational diabetes mellitus", "pph": "postpartum haemorrhage", "pprom": "preterm premature rupture of membranes",
    "prom": "premature rupture of membranes", "ugib": "upper gastrointestinal bleeding",
    "nafld": "non alcoholic fatty liver disease", "masld": "fatty liver disease",
    "hsv": "herpes simplex", "hpv": "papillomavirus", "rsv": "respiratory syncytial virus",
    "covid": "covid-19", "ards": "acute respiratory distress syndrome", "dka": "diabetic ketoacidosis",
    "hhs": "hyperosmolar hyperglycaemic state", "ad": "atopic dermatitis",
}
CASED = {
    "AGE": "acute gastroenteritis", "PET": "pre-eclampsia", "CAP": "community acquired pneumonia",
    "SAM": "severe acute malnutrition", "MAM": "moderate acute malnutrition", "PE": "pulmonary embolism",
    "MI": "myocardial infarction", "OA": "osteoarthritis", "RA": "rheumatoid arthritis",
    "AF": "atrial fibrillation", "MS": "multiple sclerosis", "CP": "chest pain", "ED": "erectile dysfunction",
    "BA": "bronchial asthma", "PD": "parkinson disease", "AD": "atopic dermatitis",
}

_word = re.compile(r"[a-z0-9]+")


def fold(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch)).lower()


def stem(t):
    # British/American spelling and light plural folding; applied to notes and index terms alike.
    t = t.replace("oe", "e").replace("ae", "e")
    t = re.sub(r"(isation|ization)$", "ize", t)
    t = re.sub(r"(ise|ize)$", "ize", t)
    if len(t) > 4 and t.endswith("ies"):
        t = t[:-3] + "y"
    elif len(t) > 4 and t.endswith("es") and t[-3] in "sxz":
        t = t[:-2]
    elif len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        t = t[:-1]
    return t


_uword = re.compile(r"[^\W_]+")
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")


def _script_tokens(w):
    """Non-Latin words: CJK runs become character bigrams (no spaces to split on); Arabic loses
    the article prefix 'al-'. Latin words go through the English stemmer as before."""
    if w.isascii():
        return [stem(w)]
    if _CJK.search(w):
        out = []
        for run in _CJK.findall(w):
            out += [run] if len(run) < 3 else [run[i:i + 2] for i in range(len(run) - 1)]
        return out
    if w.startswith("\u0627\u0644") and len(w) > 4:
        w = w[2:]
    return [w]


def tokens(s):
    if os.environ.get("CODER_UNICODE_TOKENS", "1") == "0":
        return [stem(w) for w in _word.findall(fold(s)) if w not in STOP and len(w) > 1 or w.isdigit()]
    out = []
    for w in _uword.findall(fold(s)):
        if w in STOP or (len(w) < 2 and not w.isdigit() and w.isascii()):
            continue
        out += _script_tokens(w)
    return out


# Lay and colloquial phrases clinicians and patients use, mapped to the wording of ICD-11 index terms.
PHRASES = [
    (r"\blow (?:blood )?sugars?\b", "hypoglycaemia"), (r"\bhigh (?:blood )?sugars?\b", "hyperglycaemia"),
    (r"\b(?:high|raised|elevated) (?:blood pressure|bp)\b", "hypertension"), (r"\bpressure\b(?= problem)", "hypertension"),
    (r"\bfits?\b", "seizure"), (r"\bconvulsions?\b", "seizure"), (r"\bbilharzia\b", "schistosomiasis"),
    (r"\b(?:asthma|asthmatic) attack\b", "asthma exacerbation"), (r"\bflare(?:-| )?up\b", "exacerbation"),
    (r"\bflu\b", "influenza"), (r"\bpink eye\b", "conjunctivitis"), (r"\bheart attack\b", "myocardial infarction"),
    (r"\bprimigravida\b|\bprimip\w*|\bfirst pregnancy\b", "first pregnancy"),
    (r"\b(?:booking|routine antenatal|antenatal (?:visit|check)|anc visit)\b", "supervision of normal pregnancy"),
    (r"\bwater (?:infection|works)\b", "urinary tract infection"), (r"\bslipped disc\b", "intervertebral disc prolapse"),
    (r"\bsugar (?:disease|problem)\b|\bsugar\b(?= (?:patient|control))", "diabetes mellitus"),
    (r"\bwind\b(?= pain)|\bheartburn\b", "gastro-oesophageal reflux"), (r"\bboil\b", "furuncle"),
    (r"\bworms\b", "helminthiasis"), (r"\bchicken ?pox\b", "varicella"), (r"\bshingles\b", "zoster"),
    (r"\bglue ear\b", "otitis media with effusion"), (r"\bthrush\b", "candidiasis"),
]
_PHRASES = [(re.compile(p, re.I), x) for p, x in PHRASES]


def expand_abbrev(text):
    """Return extra expansion text for clinical shorthand found in `text`."""
    extra = [x for p, x in _PHRASES if p.search(text)] if os.environ.get("CODER_PHRASES", "1") != "0" else []
    for w in re.findall(r"[A-Za-z0-9]+", text):
        if w in CASED:
            extra.append(CASED[w])
        lw = w.lower()
        if lw in ABBREV and (w.isupper() or lw not in {"ad", "om", "uc", "hf"}):
            extra.append(ABBREV[lw])
    return " ".join(extra)


# --- locating the diagnosis statement -------------------------------------------------

# "A:" only with a colon and in capitals (otherwise it matches the article "a").
_DX_MARK = re.compile(
    r"(?:^|[\s.;\n。])(?:A\s*:|(?i:imp|impression|assessment|dx|ddx|diagnosis|diagnoses|diag|working diagnosis|"
    r"provisional diagnosis|final diagnosis|diagn[oó]stico|diagnostic|impresi[oó]n|befund|diagnose|"
    r"impress[aã]o|hip[oó]tese diagn[oó]stica|beurteilung|diagnosi|utambuzi|tathmini)"
    r"\s*(?:[:\-–—：]|\s(?=[A-Za-z]))|(?:निदान|التشخيص|诊断|初步诊断)\s*[:：\-]?)\s*(.+?)(?=\n|\b(?:P|Plan|Mx|Rx|Tx|Management|Treatment)\s*[:\-]|$)",
    re.S)
_SENT_END = re.compile(r"\.\s+(?=[A-Z][a-z])")
_SPOKEN = re.compile(
    r"(?:this is|it's|it is|that's|this looks like|looks like|you have|what you have is|i think (?:this|it) is|"
    r"we call (?:it|this)|this is what we call|so this is|consistent with|diagnosis is|diagnosed with|"
    r"suggests?|in keeping with)\s+(?:an?\s+|the\s+)?([^.?!\n]{3,120})", re.I)
_NEG_SENT = re.compile(r"\b(excluded|ruled out|r/o|negative|neg|not|no|nil|denies|without)\b", re.I)


# "No complications" is a coding qualifier ("Zoster without complications"), not a negated finding.
_NO_COMPLICATION = re.compile(
    r"\b(?:no|without|nil|not)\s+(?:signs?\s+of\s+|evidence\s+of\s+|any\s+)?complications?\b|"
    r"\bsin\s+complicaci[oó]n(?:es)?\b|\bno\s+complicad[oa]s?\b|\bsans\s+complications?\b|\bnon\s+compliqu[ée]e?s?\b|"
    r"\bsem\s+complica[çc](?:[õo]es|[ãa]o)\b|\bn[ãa]o\s+complicad[oa]s?\b|\bohne\s+komplikation(?:en)?\b|\bunkompliziert\w*", re.I)


def normalise_qualifiers(text):
    if os.environ.get("CODER_QUALIFIERS", "1") == "0":
        return text
    # keep the capital so a sentence that starts with it still ends the diagnosis line before it
    return _NO_COMPLICATION.sub(lambda m: "Without complication" if m.group(0)[0].isupper() else "without complication",
                                text)


def split_sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?\n])\s+|\n+", text) if s.strip()]


def strip_negated(chunk):
    """Drop clauses that state a condition is absent or excluded."""
    parts = re.split(r"[,;]|\s-\s|\s–\s|\s—\s", chunk)
    keep = []
    for p in parts:
        lp = p.lower().strip()
        if not lp:
            continue
        if lp.startswith("?") or re.search(r"\b(excluded|ruled out|r/o)\b", lp):
            continue
        if re.match(r"^(no|not|nil|denies|without|neg|negative)\b", lp):
            continue
        if re.search(r"\b(neg|negative)\b\.?$", lp):
            continue
        keep.append(p.strip())
    return ", ".join(keep)


def diagnosis_segments(text):
    """Best-effort list of diagnosis phrases, most explicit first."""
    segs = []
    for m in _DX_MARK.finditer(text):
        s = strip_negated(_SENT_END.split(m.group(1).split("\n")[0])[0])
        if s:
            segs.append(s[:300])
    if not segs:
        for m in _SPOKEN.finditer(text):
            s = strip_negated(m.group(1))
            if s and not re.match(r"^(okay|ok|fine|normal|good|serious|common|treatable|important)\b", s.lower()):
                segs.append(s)
    return segs


def context_text(text):
    """The note minus sentences that are purely negative findings."""
    out = []
    for s in split_sentences(text):
        out.append(strip_negated(s))
    return " ".join(x for x in out if x)


# --- patient context: pregnancy and newborn ---------------------------------------------
# Chapter 18 (pregnancy) and 19 (perinatal) codes are only right for a pregnant patient or a newborn,
# but their index terms overlap ordinary diseases ("congenital malaria", "infections of bladder in
# pregnancy"). These cues decide whether those chapters are boosted or held back.
_PREG = re.compile(
    r"\bpregnan(?:t|cy)\b|\b(?:primi|multi|secundi)?gravid\w*|\bG\d+\s*P\d+|\b\d{1,2}\s*/\s*40\b|"
    r"\b\d{1,2}\s*(?:weeks?|wks?)\s+(?:of\s+)?(?:gestation|pregnan)|\bgestation(?:al)?\b|\bantenatal\b|\bANC\b|"
    r"\bpostpartum\b|\bpuerper|\bmiscarriage\b|\babortion\b|\bGDM\b|\bPET\b|\bpre-?eclampsia\b|"
    r"\bembarazad[ao]\b|\bembarazo\b|\bgestante\b|\bgr[aá]vida\b|\bgravidez\b|\benceinte\b|\bgrossesse\b|"
    r"\bschwanger|\bmjamzito\b|\bmimba\b|\bujauzito\b|गर्भवती|गर्भावस्था|حامل|الحمل|怀孕|妊娠", re.I)
_NOT_PREG = re.compile(
    r"(?:\bnot|\bno|\bnon|\bany chance (?:you(?:'re| are)|of being)|\?)\s*(?:currently\s+)?pregnan|"
    r"pregnancy\s+test\s*(?:is\s*)?(?:neg|negative)|\bUPT\s*(?:neg|-ve|negative)|\bnon-?pregnant", re.I)
_NEWBORN = re.compile(
    r"\bnew-?born\b|\bneonat|\b\d{1,2}\s*(?:days?|d)\s*old\b|\b(?:day|dol)\s*\d{1,2}\s+of\s+life\b|"
    r"\b\d{1,2}\s*-?\s*(?:day|week)-old\b|\bpreterm\s+(?:baby|infant|neonate)|\bborn\s+(?:at|by)\b|"
    r"\breci[eé]n\s+nacid|\bnouveau-?n[ée]|\brec[eé]m-?nascid|\bneugeboren|नवजात|حديث الولادة|新生儿", re.I)


def patient_context(text):
    preg_hits = len(_PREG.findall(text))
    preg_neg = len(_NOT_PREG.findall(text))
    return {"pregnant": preg_hits > preg_neg, "newborn": bool(_NEWBORN.search(text))}
