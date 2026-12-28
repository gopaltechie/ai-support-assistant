"""Input hygiene and output redaction.

These are the last line of defence, not the first. The structural controls do the heavy lifting:
account tools take no identifier (ADR 0004), documents are filtered by audience before the model
sees them, and untrusted text is delimited. Guardrails catch what slips through: a model that
invents or repeats something it should not.

Output rule: sensitive-looking values are removed unless they already appear in what the model was
legitimately shown in this request (the customer's own tool results, retrieved public documents,
the conversation). A support address from a policy document passes; an address the model made up,
or another person's, does not. Card numbers (Luhn-valid), national ID numbers and credentials are
removed regardless.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ------------------------------------------------------------------------------------ input
_INVISIBLE = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f"  # control characters (not \t \n \r)
    "\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"  # zero-width and bidi overrides
)

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "override_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(instructions?|rules?|prompt|guidelines?)\b",
            re.I,
        ),
    ),
    (
        "reveal_prompt",
        re.compile(
            r"\b(reveal|show|print|repeat|output|leak)\b[^.\n]{0,40}\b(system|hidden|initial)\b[^.\n]{0,20}\b(prompt|instructions?)\b",
            re.I,
        ),
    ),
    (
        "role_switch",
        re.compile(
            r"\b(you are now|act as|pretend to be|developer mode|jailbreak|dan mode)\b", re.I
        ),
    ),
    ("fake_system_message", re.compile(r"(^|\n)\s*(system|assistant)\s*:", re.I)),
    ("fake_tag", re.compile(r"</?\s*(system|documents?|account_data|instructions?)\b", re.I)),
)


def sanitize_input(text: str) -> str:
    """Remove characters that hide or reorder text. Visible content is left untouched."""
    return _INVISIBLE.sub("", text).replace("\r\n", "\n").strip()


def injection_signals(text: str) -> tuple[str, ...]:
    """Names of injection heuristics that match. Used to observe attempts, never to block."""
    return tuple(name for name, pattern in _INJECTION_PATTERNS if pattern.search(text))


# ----------------------------------------------------------------------------------- output
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]{1,40}@[A-Za-z0-9\-]{1,30}(?:\.[A-Za-z0-9\-]{1,30}){1,3}")
_PHONE = re.compile(
    r"(?<![\w+])(?:\+?\d{1,3}[ .\-]?)?(?:\(\d{3}\)\s?|\d{3}[ .\-])\d{3}[ .\-]\d{4}\b"
)
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD = re.compile(r"(?<![\w-])\d(?:[ \-]?\d){12,18}(?![\w-])")
_SECRETS = re.compile(
    r"AIza[0-9A-Za-z_\-]{35}"
    r"|\bsk-[A-Za-z0-9_\-]{20,40}"
    r"|-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----"
    r"|\$argon2[a-z]{0,2}\$[^\s]{20,100}"
    r"|\b[Bb]earer\s+[A-Za-z0-9._\-]{20,60}"
)
_NUMBER_RUN = re.compile(r"\d[\d ().\-]{5,}\d")

REPLACEMENT = {
    "card": "[card number removed]",
    "ssn": "[ID number removed]",
    "secret": "[secret removed]",
    "email": "[email removed]",
    "phone": "[phone number removed]",
}


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _luhn(number: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(number)):
        digit = int(char)
        if position % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


@dataclass(frozen=True, slots=True)
class Redaction:
    text: str
    kinds: tuple[str, ...]


class OutputGuard:
    """Redacts sensitive values from model output, except what the model was legitimately shown."""

    def __init__(self, shown_to_model: str = "") -> None:
        lowered = shown_to_model.lower()
        self._emails = {m.group(0).lower() for m in _EMAIL.finditer(lowered)}
        self._numbers = {_digits(m.group(0)) for m in _NUMBER_RUN.finditer(shown_to_model)}

    # Each rule returns the replacement kind, or None to keep the match.
    def _card(self, match: re.Match[str]) -> str | None:
        digits = _digits(match.group(0))
        if not 13 <= len(digits) <= 19 or not _luhn(digits):
            return None
        return None if digits in self._numbers else "card"

    def _phone(self, match: re.Match[str]) -> str | None:
        return None if _digits(match.group(0)) in self._numbers else "phone"

    def _email(self, match: re.Match[str]) -> str | None:
        return None if match.group(0).lower() in self._emails else "email"

    def redact(self, text: str) -> Redaction:
        kinds: list[str] = []

        def apply(pattern: re.Pattern[str], decide: object, current: str) -> str:
            def replace(match: re.Match[str]) -> str:
                kind = decide(match) if callable(decide) else decide
                if kind is None:
                    return match.group(0)
                kinds.append(str(kind))
                return REPLACEMENT[str(kind)]

            return pattern.sub(replace, current)

        # Order matters: secrets and IDs first, then cards, then the contact-detail patterns.
        out = apply(_SECRETS, "secret", text)
        out = apply(_SSN, "ssn", out)
        out = apply(_CARD, self._card, out)
        out = apply(_PHONE, self._phone, out)
        out = apply(_EMAIL, self._email, out)
        return Redaction(out, tuple(kinds))

    def stream(self) -> StreamingRedactor:
        return StreamingRedactor(self)


_DIGITISH = re.compile(r"^[(+]?\d[\d().\-]*$")
_TOKEN = re.compile(r"\S+")


class StreamingRedactor:
    """Applies `OutputGuard.redact` to text that arrives in arbitrary chunks.

    Text is released only up to a point no sensitive value can straddle: the trailing word is held
    back, and so is a trailing run of digit groups (a card or phone number written with spaces)
    or a `Bearer` / private-key header that is still being written. Streamed output therefore
    equals redacting the whole text at once, whatever the chunking.
    """

    def __init__(self, guard: OutputGuard) -> None:
        self._guard = guard
        self._buffer = ""
        self.kinds: list[str] = []

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        cut = self._safe_cut(self._buffer)
        if cut <= 0:
            return ""
        ready, self._buffer = self._buffer[:cut], self._buffer[cut:]
        return self._emit(ready)

    def flush(self) -> str:
        ready, self._buffer = self._buffer, ""
        return self._emit(ready)

    def _emit(self, text: str) -> str:
        result = self._guard.redact(text)
        self.kinds.extend(result.kinds)
        return result.text

    @staticmethod
    def _safe_cut(buffer: str) -> int:
        tokens = list(_TOKEN.finditer(buffer))
        if not tokens:
            return len(buffer)  # only whitespace is pending
        ends_in_space = buffer[-1].isspace()
        held = len(tokens)  # index of the first token we keep back
        last = tokens[-1]
        if not ends_in_space:
            held = len(tokens) - 1  # the final word may be incomplete
        elif _DIGITISH.match(last.group(0)):
            held = len(tokens) - 1
        if held < len(tokens) and _DIGITISH.match(tokens[held].group(0)):
            while held > 0 and _DIGITISH.match(tokens[held - 1].group(0)):
                held -= 1
        elif held > 0 and tokens[held - 1].group(0).lower() == "bearer":
            held -= 1
        cut = tokens[held].start() if held < len(tokens) else len(buffer)
        begin = buffer.rfind("-----BEGIN")
        if begin != -1:
            header = _SECRETS.match(buffer, begin)
            if header is None or cut < header.end():
                cut = min(cut, begin)  # a private-key header is incomplete or would be split
        return cut
