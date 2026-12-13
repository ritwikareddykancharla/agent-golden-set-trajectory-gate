"""PII and secret scrubbing that keeps a task executable.

Detection: Microsoft Presidio (spaCy ``en_core_web_sm``) restricted to the entity types that
identify a person or give access to an account, plus one regex recognizer for credentials
stated in the text ("password ..."). Replacement: each detected surface string gets one
surrogate for the whole task (user turns, initial environment config including dict keys,
ground-truth call arguments), so names, cards and passwords still line up between what the
user says, what the environment holds and what the correct call is. Digits are replaced
format-preservingly (same length; card numbers stay Luhn-valid; letter prefixes such as
"US" on passports are kept because the backend checks them).

After scrubbing, the ground truth is executed on the original and the scrubbed task; a scrub
is kept only if every output is identical once the surrogate map is applied to the original
output. ``scrub_task`` reports when it had to fall back.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from typing import Any

from .env import CLASS_MODULES
from .task import Task

# Presidio entity type -> our category. Everything else Presidio emits is ignored.
ENTITY_MAP = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "CREDIT_CARD": "CARD",
    "US_SSN": "ID_NUMBER",
    "US_PASSPORT": "ID_NUMBER",
    "US_DRIVER_LICENSE": "ID_NUMBER",
    "US_BANK_NUMBER": "ID_NUMBER",
    "IBAN_CODE": "ID_NUMBER",
    "IP_ADDRESS": "ID_NUMBER",
    "CREDENTIAL": "CREDENTIAL",
    "USERNAME": "USERNAME",
    "KEYED_ID": "ID_NUMBER",
    "CVV": "CARD",
}
CATEGORIES = ["PERSON", "USERNAME", "EMAIL", "PHONE", "CARD", "ID_NUMBER", "CREDENTIAL"]

# Keyword-anchored recognizers: the value after "password", "username", "passport", "CVV".
# They were added after reading the base-variant texts (see README, PII section).
_USER_RE = r"(?i)\b(?:username|user name|handle)\b\s*(?:is|:|=|as)?\s*[`'\"]?([A-Za-z][A-Za-z0-9_.\-]{2,})"
_PASSPORT_RE = r"(?i)\bpassport\b[^.\d]{0,40}?[`'\"]?([A-Z]{0,2}\d{5,})"
_CVV_RE = r"(?i)\bCVV\b[^.\d]{0,20}?(\d{3,4})\b"
_KEYED: dict[str, str] = {"CREDENTIAL": "", "USERNAME": _USER_RE, "KEYED_ID": _PASSPORT_RE, "CVV": _CVV_RE}
# A secret stated after a keyword; the value must contain a digit (cuts "password reset" etc.).
_CRED_RE = r"(?i)\b(?:password|passcode|access token|token)\b\s*(?:is|:|=)?\s*['\"]?([A-Za-z0-9_\-!@#$%^&*]*\d[A-Za-z0-9_\-!@#$%^&*]*)"

SURROGATE_NAMES = [
    "Avery",
    "Blake",
    "Corin",
    "Dana",
    "Ellis",
    "Farren",
    "Gale",
    "Harper",
    "Indra",
    "Jules",
    "Kendry",
    "Lorne",
    "Marlo",
    "Nevin",
    "Oriel",
    "Pell",
    "Quill",
    "Rowan",
    "Sable",
    "Tamsin",
    "Ulric",
    "Vesna",
    "Wren",
    "Yara",
    "Zeke",
    "Arlo",
    "Brin",
    "Cass",
    "Dorian",
    "Emrys",
    "Fenn",
    "Greer",
    "Hollis",
    "Ione",
    "Jory",
    "Kit",
    "Lisle",
    "Merritt",
    "Noor",
    "Odell",
    "Perrin",
    "Reeve",
    "Sorrel",
    "Teague",
    "Vale",
    "Wynn",
    "Yarrow",
    "Zarek",
]


@dataclass
class Detection:
    text: str
    category: str
    start: int
    end: int
    score: float


def api_vocabulary() -> set[str]:
    """Words that belong to the tool APIs rather than to users: every identifier-like token in
    the function docs and in the backend source (class names, product names such as Twitter,
    airport codes in the travel backend's tables). Derived from the code, not from labels."""
    from pathlib import Path

    here = Path(__file__).parent
    docs = " ".join(p.read_text() for p in (here / "funcdocs").glob("*.json"))
    code = " ".join(p.read_text() for p in (here / "backends").glob("*.py"))
    vocab = set(re.findall(r"[A-Za-z][A-Za-z0-9_]+", docs))
    # From the backend tables take only all-caps codes (airports, tickers); capitalised words
    # there include the backends' default user names, which must stay detectable.
    vocab |= set(re.findall(r"\b[A-Z]{2,5}\b", code))
    vocab |= set(CLASS_MODULES)
    return vocab


class Detector:
    """Presidio analyzer with a small spaCy model. Built lazily (spaCy load takes ~1 s)."""

    def __init__(
        self, score_threshold: float = 0.4, allow_list: set[str] | None = None, credentials: bool = True
    ) -> None:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
            }
        )
        self.engine = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
        self.keyed = dict(_KEYED, CREDENTIAL=_CRED_RE) if credentials else {}
        for ent, rx in self.keyed.items():
            self.engine.registry.add_recognizer(
                PatternRecognizer(supported_entity=ent, patterns=[Pattern(ent.lower(), rx, 0.6)])
            )
        self.threshold = score_threshold
        self.allow = allow_list or set()

    def detect(self, text: str) -> list[Detection]:
        out: list[Detection] = []
        results = self.engine.analyze(text, language="en", entities=list(ENTITY_MAP), score_threshold=self.threshold)
        for r in results:
            start, end = r.start, r.end
            if r.entity_type in self.keyed:  # keep only the captured value, not the keyword
                m = re.search(self.keyed[r.entity_type], text[start:end])
                if m:
                    start, end = start + m.start(1), start + m.end(1)
            span = text[start:end].strip(" '\".,")
            if not span or (self.allow and all(tok in self.allow for tok in span.split())):
                continue
            out.append(Detection(span, ENTITY_MAP[r.entity_type], start, end, r.score))
        return _dedupe(out)


def _dedupe(dets: list[Detection]) -> list[Detection]:
    """Drop detections contained in a longer one; prefer the higher score on exact ties."""
    dets = sorted(dets, key=lambda d: (d.start, -(d.end - d.start), -d.score))
    kept: list[Detection] = []
    for d in dets:
        if any(k.start <= d.start and d.end <= k.end for k in kept):
            continue
        kept.append(d)
    return kept


# --------------------------------------------------------------------- surrogates
def _rng(seed_text: str) -> random.Random:
    return random.Random(int(hashlib.sha256(seed_text.encode()).hexdigest()[:12], 16))


def _luhn_fix(digits: str) -> str:
    body = [int(c) for c in digits[:-1]]
    total = 0
    for i, d in enumerate(reversed(body)):
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return digits[:-1] + str((10 - total % 10) % 10)


def surrogate(text: str, category: str, used: set[str]) -> str:
    rng = _rng(category + ":" + text)
    for _ in range(50):
        if category == "PERSON":
            parts = text.split()
            out = " ".join(rng.choice(SURROGATE_NAMES) for _ in parts)
        elif category == "USERNAME":
            prefix = "@" if text.startswith("@") else ""
            out = f"{prefix}{rng.choice(SURROGATE_NAMES).lower()}{rng.randint(10, 99)}"
        elif category == "EMAIL":
            out = f"{rng.choice(SURROGATE_NAMES).lower()}{rng.randint(10, 99)}@example.org"
        elif category == "CREDENTIAL":
            out = "".join(
                rng.choice("abcdefghijkmnpqrstuvwxyz") if c.isalpha() else rng.choice("23456789") if c.isdigit() else c
                for c in text
            )
        elif not any(c.isdigit() for c in text):
            out = "".join(rng.choice("abcdefghijkmnpqrstuvwxyz") if c.isalpha() else c for c in text)
        else:  # digits replaced, letters and punctuation kept (passport 'US' prefix, dashes)
            out = "".join(rng.choice("0123456789") if c.isdigit() else c for c in text)
            if category == "CARD" and out.isdigit() and len(out) >= 12:
                out = _luhn_fix(out)
        if out != text and out not in used:
            used.add(out)
            return out
    raise RuntimeError(f"could not find a surrogate for {category}")


# --------------------------------------------------------------------- application
def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in (_strings(k) + _strings(v))]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def _compile(mapping: dict[str, str]) -> re.Pattern[str] | None:
    if not mapping:
        return None
    keys = sorted(mapping, key=len, reverse=True)
    return re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(k) for k in keys) + r")(?![A-Za-z0-9_])")


def apply_map(obj: Any, mapping: dict[str, str], pat: re.Pattern[str] | None = None) -> Any:
    pat = pat if pat is not None else _compile(mapping)
    if pat is None:
        return obj
    if isinstance(obj, str):
        return pat.sub(lambda m: mapping[m.group(1)], obj)
    if isinstance(obj, dict):
        return {apply_map(k, mapping, pat): apply_map(v, mapping, pat) for k, v in obj.items()}
    if isinstance(obj, list):
        return [apply_map(v, mapping, pat) for v in obj]
    return obj


@dataclass
class ScrubReport:
    task_id: str
    detections: list[dict[str, Any]] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    executable: bool = True
    fallback: str | None = None


def scrub_task(task: Task, detector: Detector) -> tuple[Task, ScrubReport]:
    rep = ScrubReport(task.id)
    texts = [t for t in task.turns if t] + [s for s in _strings(task.initial_config) if len(s) < 2000]
    found: dict[str, str] = {}
    for text in texts:
        for d in detector.detect(text):
            found.setdefault(d.text, d.category)
    used: set[str] = set()
    for surface, cat in sorted(found.items()):
        if cat == "PERSON":  # map each name token, so 'Michael' and 'Michael Thompson' agree
            for tok in surface.split():
                if tok[:1].isupper() and tok not in rep.mapping:
                    rep.mapping[tok] = surrogate(tok, cat, used)
        elif surface not in rep.mapping:
            rep.mapping[surface] = surrogate(surface, cat, used)
        rep.detections.append({"text": surface, "category": cat})
    if not rep.mapping:
        return task, rep
    scrubbed, ok, why = _scrubbed(task, rep.mapping)
    if not ok:
        # Keep surrogates one at a time and drop any that change behaviour (typically a false
        # positive such as an airport code read as a name).
        kept: dict[str, str] = {}
        for k, v in sorted(rep.mapping.items()):
            trial = dict(kept, **{k: v})
            _, ok_k, why_k = _scrubbed(task, trial)
            if ok_k:
                kept = trial
            else:
                rep.rejected.append({"text": k, "reason": why_k})
        rep.mapping = kept
        scrubbed, ok, why = _scrubbed(task, kept)
        if not ok:  # should not happen: every kept key passed with the earlier ones
            rep.executable, rep.fallback = False, why
            return task, rep
    return scrubbed, rep


def _scrubbed(task: Task, mapping: dict[str, str]) -> tuple[Task, bool, str | None]:
    if not mapping:
        return task, True, None
    scrubbed = Task.from_json(apply_map(task.to_json(), mapping))
    scrubbed.id, scrubbed.scenario, scrubbed.variant = task.id, task.scenario, task.variant
    scrubbed.domain, scrubbed.difficulty, scrubbed.source = task.domain, task.difficulty, task.source
    scrubbed.involved_classes = task.involved_classes
    ok, why = same_behaviour(task, scrubbed, mapping)
    return scrubbed, ok, why


def same_behaviour(orig: Task, scrubbed: Task, mapping: dict[str, str]) -> tuple[bool, str | None]:
    """Ground truth on the scrubbed task must produce the original outputs with the
    surrogate map applied (same errors, same results)."""
    from .grading import ground_truth_rollout

    try:
        a = ground_truth_rollout(orig)
        b = ground_truth_rollout(scrubbed)
    except Exception as exc:  # a surrogate broke a call
        return False, f"ground truth no longer executes: {exc}"
    pat = _compile(mapping)
    for ra, rb in zip(a.calls, b.calls, strict=True):
        for ca, cb in zip(ra, rb, strict=True):
            if ca.error != cb.error or apply_map(ca.output, mapping, pat) != cb.output:
                return False, f"output changed for {ca.name}"
    return True, None


def detections_json(dets: list[Detection]) -> str:
    return json.dumps([d.__dict__ for d in dets])
