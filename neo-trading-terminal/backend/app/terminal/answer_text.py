"""Deterministic clean-up of model answers before they reach the user.

The specialists are told to answer in plain English without identifiers or source
bookkeeping. Small local models still slip, so this removes what the user should
never have to read: evidence/snapshot IDs, provider and cache metadata lines, raw
ISO timestamps and "based on the provided snapshot" preambles. It never changes
numbers or sentences that carry meaning.
"""
import re
from datetime import datetime, timedelta, timezone

UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
ISO = re.compile(r'\b(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?\b')
_LABEL = (r'(?:evidence|snapshot|report|risk report|run|conversation|request)\s*ids?'
          r'|data\s*(?:source|provider|freshness)|source(?:\s*observed\s*at)?|provider|cache\s*age'
          r'|retrieved(?:\s*at)?|recorded\s*at|exchange\s*freshness|note\s*on\s*exchange\s*freshness'
          r'|cited\s*evidence|provenance')
# A whole line (bullet, table row or sentence) whose subject is source bookkeeping.
META_LINE = re.compile(r'^\s*(?:[-*•]|\d+[.)])?\s*(?:\|\s*)?[*_`]*(?:' + _LABEL + r')[*_`]*\s*(?:[:|=-]|\(|$)', re.I)
PREAMBLE = re.compile(
    r'^\s*(?:based\s+(?:\*\*)?(?:exclusively|solely|only|entirely)?(?:\*\*)?\s*on\s+the\s+'
    r'(?:provided|supplied|current|available|latest)\s+[\w\s&-]{0,40}?(?:snapshot|evidence|data|report)'
    r'[^.:\n]{0,60}[,.:]\s*)', re.I)
# A sentence whose only job is naming where the data came from.
SOURCE_SENTENCE = re.compile(
    r'(?:^|(?<=[.!?]\s))(?:the\s+)?(?:data|figures|numbers|prices|information|snapshot)\s+(?:here\s+)?'
    r'(?:comes?|came|is|are|was|were)\s+(?:sourced\s+|taken\s+|retrieved\s+|fetched\s+|pulled\s+)?from\b[^.!?\n]*[.!?]?\s*', re.I)
EMPTY_WRAP = re.compile(r'(`\s*`|\(\s*[,;]?\s*\)|\[\s*\]|\[\s*\'\s*\'\s*\])')
IST = timezone(timedelta(hours=5, minutes=30))


def _ist(match):
    day, hh, mm, tz = match.group(1), int(match.group(2)), int(match.group(3)), match.group(4)
    try:
        moment = datetime.fromisoformat(f'{day}T{hh:02d}:{mm:02d}:00')
    except ValueError:
        return match.group(0)
    if tz:
        offset = timezone.utc if tz == 'Z' else timezone(timedelta(
            hours=int(tz[:3]), minutes=int(tz[0] + tz[-2:])))
        moment = moment.replace(tzinfo=offset).astimezone(IST)
    return moment.strftime('%d %b %Y, %I:%M %p').replace(' 0', ' ').lstrip('0') + (' IST' if tz else '')


def _drop_empty_headings(lines):
    out = []
    for i, line in enumerate(lines):
        if line.lstrip().startswith('#'):
            rest = [l for l in lines[i + 1:] if l.strip()]
            if not rest or rest[0].lstrip().startswith('#'):
                continue
        out.append(line)
    return out


def tidy_answer(text):
    if not isinstance(text, str) or not text.strip():
        return text
    lines = []
    for line in text.replace('\r\n', '\n').split('\n'):
        if META_LINE.match(line):
            continue
        had_text = bool(line.strip())
        line = SOURCE_SENTENCE.sub('', PREAMBLE.sub('', line))
        if had_text and not line.strip():
            continue
        if UUID.search(line):
            line = UUID.sub('', line)
            line = EMPTY_WRAP.sub('', line)
            if not re.search(r'[A-Za-z0-9₹]', re.sub(r'[*_`|:\-•\s]', '', line)):
                continue
        line = ISO.sub(_ist, line)
        lines.append(line.rstrip())
    lines = _drop_empty_headings(lines)
    cleaned = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()
    if cleaned and cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned or text.strip()


def tidy_result(result):
    """Clean the user-facing answer of any chat result dict in place."""
    if isinstance(result, dict) and isinstance(result.get('answer'), str):
        result['answer'] = tidy_answer(result['answer'])
    return result
