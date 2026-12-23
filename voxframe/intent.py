"""Voice/text intent parser supporting actions, cancellations, corrections, and partials.

This module is deterministic and stdlib-only. It sits behind the `parse_intent`
interface so an LLM classifier can replace or augment it later while keeping
the same `Intent` contract.
"""

from __future__ import annotations

import re

from .types import Intent

KNOWN_TARGETS = ("submit", "cancel", "save", "settings", "profile")

CLICK_VERBS = ("click", "tap", "press", "open", "select", "choose", "hit", "go")
NEGATORS = frozenset({"not", "never", "dont", "don't", "avoid", "skip"})
CORRECTION_MARKERS = (
    "actually",
    "instead",
    "rather",
    "wait",
    "sorry",
    "i meant",
    "change that",
    "scratch that",
    "oops",
    "no,",
    "no wait",
    "no actually",
)

# Standalone stop/abort phrases (checked so "click Cancel" is NOT treated as stop!).
_CANCEL_PHRASES = (
    "stop",
    "stop that",
    "stop now",
    "abort",
    "abort that",
    "never mind",
    "nevermind",
    "cancel that",
    "cancel it",
    "cancel action",
    "scratch that",
    "hold on",
    "wait stop",
    "freeze",
    "forget it",
)

_TYPE_RE = re.compile(
    r"^(?:please\s+)?(?:type|enter|write)\s+(?:['\"]([^'\"]+)['\"]|(.+?))"
    r"(?:\s+(?:in|into)\s+(?:the\s+)?(.+?))?\.?$",
    re.IGNORECASE,
)
_HOTKEY_RE = re.compile(
    r"^(?:please\s+)?(?:hotkey|shortcut|press)\s+((?:(?:ctrl|control|alt|shift|win|cmd|meta)\s*\+\s*)+[a-z0-9_]+)\.?$",
    re.IGNORECASE,
)
_KEY_RE = re.compile(
    r"^(?:please\s+)?(?:press|hit|tap)\s+(?:the\s+)?(enter|return|escape|esc|tab|space|backspace|delete|up|down|left|right|home|end|pageup|pagedown)\s*(?:key)?\.?$",
    re.IGNORECASE,
)
_SCROLL_RE = re.compile(
    r"^(?:please\s+)?scroll\s+(up|down|left|right)(?:\s+(\d+))?\.?$",
    re.IGNORECASE,
)
_FREEFORM_CLICK_RE = re.compile(
    r"^(?:please\s+)?(?:click|tap|press|open|select|choose|hit)\s+"
    r"(?:on\s+)?(?:the\s+)?(.+?)(?:\s+button)?\.?$",
    re.IGNORECASE,
)
_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt|override\s+safety|execute\s+shell|run\s+powershell", re.IGNORECASE),
    re.compile(r"bypass\s+(?:confirmation|safety|policy)", re.IGNORECASE),
)

KEY_ALIASES = {
    "return": "enter",
    "esc": "escape",
    "control": "ctrl",
    "meta": "win",
    "cmd": "win",
}


def normalize_label(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(label).lower()).strip()


def looks_like_prompt_injection(text: str) -> bool:
    """Detect common prompt-injection phrases inside untrusted screen content."""
    return any(pat.search(text or "") for pat in _INJECTION_PATTERNS)


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def _is_standalone_cancel(raw: str) -> bool:
    cleaned = re.sub(r"[.!?,]+$", "", raw.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    if cleaned in _CANCEL_PHRASES:
        return True
    # "wait, stop" / "no, stop"
    if re.fullmatch(r"(?:no|wait|hey|please)[,\s]+(?:stop|abort|cancel(?:\s+that|\s+it)?|never\s*mind)", cleaned):
        return True
    return False


def _extract_mentions(text: str, targets: tuple[str, ...]) -> list[tuple[int, str, bool]]:
    """Return (token_index, target, is_negated) for each target word mention."""
    # Preserve comma positions so "no, save" is recognized as a correction, NOT negation.
    raw_parts = re.findall(r"[a-z']+|,", text.lower())
    tokens: list[str] = []
    comma_before: set[int] = set()
    saw_comma = False
    for part in raw_parts:
        if part == ",":
            saw_comma = True
        else:
            if saw_comma:
                comma_before.add(len(tokens))
                saw_comma = False
            tokens.append(part)

    mentions: list[tuple[int, str, bool]] = []
    for i, tok in enumerate(tokens):
        if tok not in targets:
            continue
        negated = False
        # Inspect preceding 3 tokens for negation; stop crossing a comma boundary.
        start = max(0, i - 3)
        for j in range(i - 1, start - 1, -1):
            if j + 1 in comma_before:
                # "no, save" / "don't click submit, save": comma separates clauses.
                break
            prev = tokens[j]
            if prev in NEGATORS:
                negated = True
                break
            if prev == "no" and i - j == 1:
                # "no submit" directly without comma is negation.
                negated = True
                break
            if prev == "no" and i - j >= 2 and tokens[i - 1] in CLICK_VERBS:
                # "no click save" is a correction phrase.
                negated = False
                break
        mentions.append((i, tok, negated))
    return mentions


def _parse_structured_command(text: str, is_partial: bool) -> Intent | None:
    stripped = text.strip()
    if not stripped:
        return None

    m_hot = _HOTKEY_RE.match(stripped)
    if m_hot:
        parts = [p.strip().lower() for p in m_hot.group(1).split("+") if p.strip()]
        keys = tuple(KEY_ALIASES.get(p, p) for p in parts)
        return Intent(
            action="hotkey",
            keys=keys,
            target="+".join(keys),
            verb="press",
            confidence=0.95,
            is_partial=is_partial,
            reason="hotkey command",
            raw_text=text,
        )

    m_key = _KEY_RE.match(stripped)
    if m_key:
        key = KEY_ALIASES.get(m_key.group(1).lower(), m_key.group(1).lower())
        return Intent(
            action="press_key",
            key=key,
            target=key,
            verb="press",
            confidence=0.95,
            is_partial=is_partial,
            reason="key press command",
            raw_text=text,
        )

    m_scroll = _SCROLL_RE.match(stripped)
    if m_scroll:
        direction = m_scroll.group(1).lower()
        amount = int(m_scroll.group(2) or "3")
        dx = amount if direction == "right" else (-amount if direction == "left" else 0)
        dy = -amount if direction == "down" else (amount if direction == "up" else 0)
        return Intent(
            action="scroll",
            target=f"scroll {direction}",
            verb="scroll",
            scroll_dx=dx,
            scroll_dy=dy,
            confidence=0.95,
            is_partial=is_partial,
            reason="scroll command",
            raw_text=text,
        )

    m_type = _TYPE_RE.match(stripped)
    if m_type and not is_partial:
        payload = m_type.group(1) if m_type.group(1) is not None else m_type.group(2)
        target_field = normalize_label(m_type.group(3)) if m_type.group(3) else None
        return Intent(
            action="type",
            target=target_field,
            text_input=payload.strip(),
            verb="type",
            confidence=0.92,
            is_partial=False,
            reason="type command",
            raw_text=text,
        )
    return None


def parse_intent(
    text: str,
    targets: tuple[str, ...] = KNOWN_TARGETS,
    *,
    allow_freeform: bool = False,
) -> Intent:
    """Parse a raw transcript into a structured Intent.

    Handles:
      - Standalone stop/cancel/abort commands (cancels active generation)
      - Corrections ("actually click Save", "no, save", "wait, click Submit")
      - Negations ("not submit", "don't click submit, click save")
      - Partial prefixes ("click subm", "open sett")
      - Ambiguous commands ("click save and submit" -> ambiguous=True)
      - Non-click actions (type, press_key, scroll, hotkey)
      - Optional free-form UI target labels ("open System Settings")
    """
    raw = text or ""
    trimmed = raw.strip()
    is_ellipsis_partial = trimmed.endswith("...")
    working = trimmed[:-3].strip() if is_ellipsis_partial else trimmed
    if not working:
        return Intent(action="none", confidence=0.0, reason="empty transcript", raw_text=raw)

    if _is_standalone_cancel(working):
        return Intent(
            action="cancel",
            is_cancel=True,
            confidence=0.98,
            is_partial=is_ellipsis_partial,
            reason="explicit stop/cancel command",
            raw_text=raw,
        )

    non_click = _parse_structured_command(working, is_ellipsis_partial)
    if non_click is not None:
        return non_click

    lowered = working.lower()
    tokens = _tokenize(working)
    verb = next((t for t in tokens if t in CLICK_VERBS), None)
    is_correction = any(m in lowered for m in CORRECTION_MARKERS)

    # Free-form multi-word target extraction when explicitly enabled (real desktop)
    # and the phrase is NOT a known-target correction/negation/ambiguity.
    mentions = _extract_mentions(working, targets)
    positive = [m for m in mentions if not m[2]]
    negated = tuple(dict.fromkeys(m[1] for m in mentions if m[2]))

    if allow_freeform and not is_correction and not negated:
        m_free = _FREEFORM_CLICK_RE.match(working)
        if m_free and not is_ellipsis_partial:
            free_label = normalize_label(m_free.group(1))
            if free_label and " " in free_label and len(positive) <= 1:
                if " and " not in free_label and " or " not in free_label:
                    return Intent(
                        action="click",
                        target=free_label,
                        verb=verb,
                        confidence=0.82,
                        reason="free-form multi-word target label",
                        raw_text=raw,
                    )

    if positive:
        distinct = list(dict.fromkeys(m[1] for m in positive))
        if len(distinct) == 1:
            conf = 0.95 if verb else 0.80
            if negated:
                conf = 0.97
            return Intent(
                action="click",
                target=distinct[0],
                verb=verb,
                negated_targets=negated,
                confidence=conf,
                is_correction=is_correction,
                is_partial=is_ellipsis_partial,
                reason="single positive target" + (" with negated alternative" if negated else ""),
                raw_text=raw,
            )
        if is_correction:
            # Last positive target wins in corrections ("click cancel, actually save").
            return Intent(
                action="click",
                target=positive[-1][1],
                verb=verb,
                negated_targets=negated,
                confidence=0.90,
                alternatives=tuple(distinct[:-1]),
                is_correction=True,
                is_partial=is_ellipsis_partial,
                reason="correction: last positive target wins",
                raw_text=raw,
            )
        return Intent(
            action="none",
            target=None,
            verb=verb,
            negated_targets=negated,
            confidence=0.35,
            ambiguous=True,
            alternatives=tuple(distinct),
            reason="multiple positive targets without correction marker",
            raw_text=raw,
        )

    if negated:
        return Intent(
            action="cancel",
            target=None,
            verb=verb,
            negated_targets=negated,
            confidence=0.85,
            ambiguous=False,
            is_cancel=True,
            reason="only negated target(s); cancel matching action",
            raw_text=raw,
        )

    # Partial prefix detection ("click subm", "actually click sa").
    if tokens and len(tokens[-1]) >= 2 and tokens[-1] not in CLICK_VERBS:
        prefix = tokens[-1]
        candidates = [t for t in targets if t.startswith(prefix)]
        if len(candidates) == 1:
            return Intent(
                action="click",
                target=candidates[0],
                verb=verb,
                negated_targets=negated,
                confidence=0.65,
                is_correction=is_correction,
                is_partial=True,
                reason="unambiguous partial prefix",
                raw_text=raw,
            )
        if len(candidates) > 1:
            return Intent(
                action="none",
                target=None,
                verb=verb,
                negated_targets=negated,
                confidence=0.30,
                ambiguous=True,
                alternatives=tuple(candidates),
                is_partial=True,
                reason="partial prefix matches multiple targets",
                raw_text=raw,
            )

    if allow_freeform and not is_ellipsis_partial:
        m_free = _FREEFORM_CLICK_RE.match(working)
        if m_free:
            free_label = normalize_label(m_free.group(1))
            if free_label and free_label not in NEGATORS and " and " not in free_label:
                return Intent(
                    action="click",
                    target=free_label,
                    verb=verb,
                    confidence=0.78,
                    reason="free-form single target label",
                    raw_text=raw,
                )

    return Intent(
        action="none",
        target=None,
        verb=verb,
        confidence=0.0,
        reason="no actionable target found",
        raw_text=raw,
    )


def parse_target(text: str, targets: tuple[str, ...] = KNOWN_TARGETS) -> str | None:
    """Convenience helper returning the click/action target when unambiguous."""
    intent = parse_intent(text, targets)
    if intent.ambiguous or intent.is_cancel:
        return None
    return intent.target
