import re

CONTRACT_PATTERNS = re.compile(r"\\b(contract|two-way|waiver|sign(ed|ing)?|roster move|g league|assigned to)\\b", re.I)
AVAILABILITY_PATTERNS = re.compile(r"\b(available|active|will play|cleared to play|is available)\b", re.I)
RECAP_PATTERNS = re.compile(r"\b(scored|points|rebounds|assists|recap|performance|highlights)\b", re.I)

def classify_report_type(status=None, reason=None, fantasy_status=None, injury_type=None):
    text = (reason or "").lower()
    if CONTRACT_PATTERNS.search(text):
        return "contract"
    if AVAILABILITY_PATTERNS.search(text) and not re.search(r"\b(injur|hamstring|knee|ankle|out|questionable|doubtful)\b", text):
        return "availability"
    if RECAP_PATTERNS.search(text) and not re.search(r"\b(injur|hamstring|knee|ankle|out|questionable|doubtful)\b", text):
        return "recap"
    if injury_type or re.search(r"\b(injur|hamstring|knee|ankle|out|questionable|doubtful|probable|day-to-day|sidelined|miss)\b", text):
        return "medical"
    if status and str(status).lower() in {"out","day-to-day","day to day"}:
        return "medical"
    if fantasy_status and str(fantasy_status).upper() in {"OUT","GTD","OFS"}:
        return "medical"
    if not text:
        return "unknown"
    return "non_medical"
