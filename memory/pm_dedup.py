"""
LifeOS Operator — near-duplicate detection for prospective memory.

pm_search is a SQL LIKE substring matcher, so "search before add" silently
misses reworded restatements of the same commitment ("send Marisa the deck"
vs "get the deck over to Marisa"). This module catches those at add time.

Stdlib only — difflib sequence similarity combined with token-set overlap,
because neither alone is sufficient: sequence similarity misses reordering,
token overlap misses near-identical phrasings that share few whole words.

Adapted from Edwin's tools/pm-dedup/dedup_core.py.
"""

import re
from difflib import SequenceMatcher

# Words that carry no discriminating signal in a commitment description.
STOPWORDS = {
    "a", "an", "and", "the", "to", "for", "of", "on", "in", "at", "by",
    "with", "from", "about", "into", "over", "up", "out", "off",
    "i", "me", "my", "we", "our", "you", "your", "he", "she", "it", "they",
    "is", "are", "was", "were", "be", "been", "being", "am",
    "do", "does", "did", "done", "will", "would", "should", "can", "could",
    "get", "got", "make", "made", "need", "needs", "needed",
    "that", "this", "these", "those", "then", "than", "so", "but", "or",
}

# Similarity at or above this on either measure flags a candidate duplicate.
SEQUENCE_THRESHOLD = 0.82
TOKEN_THRESHOLD = 0.70


def normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokens(text: str) -> set:
    """Content-bearing tokens, stopwords removed."""
    return {t for t in normalize(text).split() if t not in STOPWORDS and len(t) > 1}


def sequence_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()


def token_similarity(a: str, b: str) -> float:
    """Jaccard overlap of content tokens. 0.0 when either side has none."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def similarity(a: str, b: str) -> dict:
    seq = sequence_similarity(a, b)
    tok = token_similarity(a, b)
    return {
        "sequence": round(seq, 3),
        "token": round(tok, 3),
        "is_match": seq >= SEQUENCE_THRESHOLD or tok >= TOKEN_THRESHOLD,
    }


def find_matches(description: str, existing: list, counterparty: str = "") -> list:
    """Return existing items that look like restatements of `description`.

    `existing` is a list of dicts with at least id/description; counterparty,
    due_date and status are used for display and scoring when present.
    A differing non-empty counterparty demotes a match — "send the deck to
    Marisa" and "send the deck to Ben" are two commitments, not one.
    """
    matches = []
    for item in existing:
        scores = similarity(description, item.get("description", ""))
        if not scores["is_match"]:
            continue

        other_cp = (item.get("counterparty") or "").strip().lower()
        this_cp = (counterparty or "").strip().lower()
        if this_cp and other_cp and this_cp != other_cp:
            # Same wording, different person — only flag on a very strong
            # textual match, and mark it so the caller can see why.
            if scores["sequence"] < 0.95:
                continue
            scores["counterparty_differs"] = True

        matches.append({**item, "match": scores})

    matches.sort(key=lambda m: max(m["match"]["sequence"], m["match"]["token"]), reverse=True)
    return matches
