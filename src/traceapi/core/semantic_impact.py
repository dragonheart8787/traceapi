"""Semantic / Policy Impact Analysis — text stricter/looser, regulatory risk index.

For text content (e.g. policies, terms):
  - Detect if terms got stricter or looser (length, keyword heuristics)
  - Regulatory impact indicator
  - Risk index (0–1)
"""

from __future__ import annotations

import re
from typing import Any


# Keywords that suggest stricter/looser when added/removed
STRICTER_PATTERNS = [
    r"\b(must|shall|required|obligation|prohibit|forbidden|penalty|liability)\b",
    r"\b(terminate|revoke|cancel)\b",
    r"\b(legal|law|comply|regulation)\b",
]
LOOSER_PATTERNS = [
    r"\b(may|optional|discretion)\b",
    r"\b(waive|exception)\b",
]


def analyze_text_diff(
    old_text: str,
    new_text: str,
) -> dict[str, Any]:
    """Analyze semantic impact of text change (stricter/looser, risk)."""
    old_norm = old_text.strip()
    new_norm = new_text.strip()
    old_len = len(old_norm)
    new_len = len(new_norm)
    len_ratio = new_len / old_len if old_len > 0 else 1.0

    added = new_norm
    removed = old_norm
    for w in new_norm.split():
        removed = removed.replace(w, " ", 1)
    added_chars = len(added.replace(" ", ""))
    removed_chars = len(removed.replace(" ", ""))

    stricter_score = 0.0
    looser_score = 0.0
    for pat in STRICTER_PATTERNS:
        new_count = len(re.findall(pat, new_norm, re.I))
        old_count = len(re.findall(pat, old_norm, re.I))
        stricter_score += max(0, new_count - old_count) * 0.2
    for pat in LOOSER_PATTERNS:
        new_count = len(re.findall(pat, new_norm, re.I))
        old_count = len(re.findall(pat, old_norm, re.I))
        looser_score += max(0, new_count - old_count) * 0.15

    # Direction: stricter if length grew and more obligation words, else looser
    direction = "stricter" if stricter_score > looser_score else ("looser" if looser_score > stricter_score else "neutral")
    regulatory_impact = "high" if stricter_score >= 0.5 else ("low" if looser_score >= 0.3 else "medium")

    risk_index = min(1.0, stricter_score * 0.5 + (0.2 if len_ratio > 1.2 else 0) + (0.1 if regulatory_impact == "high" else 0))

    return {
        "direction": direction,
        "length_ratio": round(len_ratio, 2),
        "stricter_score": round(stricter_score, 2),
        "looser_score": round(looser_score, 2),
        "regulatory_impact": regulatory_impact,
        "risk_index": round(risk_index, 2),
    }


def analyze_diff_for_semantic_impact(diff_data: dict[str, Any]) -> dict[str, Any]:
    """Apply semantic impact to JSON/text diff changes."""
    changes = diff_data.get("changes", [])
    text_changes: list[dict[str, Any]] = []
    for c in changes:
        if c.get("op") != "replace":
            continue
        old_v = c.get("old")
        new_v = c.get("new")
        if isinstance(old_v, str) and isinstance(new_v, str) and len(old_v) + len(new_v) > 50:
            analysis = analyze_text_diff(old_v, new_v)
            text_changes.append({
                "path": c.get("path"),
                **analysis,
            })

    if not text_changes:
        return {"has_text_changes": False, "text_analyses": []}

    max_risk = max(t["risk_index"] for t in text_changes)
    return {
        "has_text_changes": True,
        "text_analyses": text_changes,
        "max_risk_index": round(max_risk, 2),
        "overall_direction": "stricter" if sum(1 for t in text_changes if t["direction"] == "stricter") > sum(1 for t in text_changes if t["direction"] == "looser") else "looser",
    }
