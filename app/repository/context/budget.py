"""Deterministic token estimation and budget enforcement."""

from __future__ import annotations

import math
from dataclasses import dataclass

_TRUNCATION_MARKER = "\n... [truncated]"


def estimate_tokens(text: str) -> int:
    """Estimate tokens deterministically from character count.

    This is intentionally conservative and provider-independent: roughly four
    characters per token. It is an estimate, never a billed token count.
    """

    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


@dataclass
class TokenBudget:
    """Track context consumption against an explicit budget."""

    limit: int
    used: int = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def reserve(self, tokens: int) -> None:
        self.used += max(0, tokens)

    def fit(self, text: str, *, minimum_tokens: int = 8) -> tuple[str, int, bool]:
        """Fit text into the remaining budget, truncating only when necessary."""

        if not text:
            return "", 0, False
        required = estimate_tokens(text)
        if required <= self.remaining:
            self.used += required
            return text, required, False

        if self.remaining < minimum_tokens:
            return "", 0, True

        allowed_chars = max(0, self.remaining * 4 - len(_TRUNCATION_MARKER))
        if allowed_chars <= 0:
            return "", 0, True
        truncated = text[:allowed_chars].rstrip() + _TRUNCATION_MARKER
        used = estimate_tokens(truncated)
        self.used += used
        return truncated, used, True
