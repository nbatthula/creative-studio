"""Deterministic checks for claims a brief can't back up. These run in code, not in the model."""

from __future__ import annotations

import re

RULES: dict[str, list[str]] = {
    "medical": [
        r"\bcures?\b", r"\btreats?\b", r"\bheals?\b", r"\bprevents?\b", r"\bdiagnos\w*",
        r"\bclinically proven\b", r"\balleviat\w*", r"\bdetox\w*", r"\bweight loss\b",
    ],
    "financial": [r"\bguaranteed (returns?|profits?|income)\b", r"\brisk[- ]free\b", r"\bget rich\b"],
    "absolute": [r"\bguarantee[sd]?\b", r"\b100% (safe|effective|natural|pure)\b", r"#1\b",
                 r"\bbest in the world\b", r"\bthe only\b"],
}


def find_violations(text: str) -> list[str]:
    """Return one entry per matched phrase, e.g. 'medical: "cures"'."""
    hits: list[str] = []
    for category, patterns in RULES.items():
        for pattern in patterns:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                hits.append(f'{category}: "{match.group(0)}"')
    return hits
