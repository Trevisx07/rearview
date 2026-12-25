"""Removes secrets from text and JSON before anything is stored.

Every rule starts at a fixed literal and every open-ended prefix is bounded, so matching
stays close to linear on large tool output.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from rearview.jsontypes import JsonValue

_SECRET_WORD = (
    r"(?:secret|passw(?:or)?d|passphrase|credential|"
    r"token(?!s|iz|_?count|_?limit|_?usage|_?budget)|"
    r"(?:api|access|private|signing|encryption|auth)[_-]?key)"
)
_SECRET_HINTS = ("secret", "passw", "passphrase", "credential", "token", "key")
_KEY_TAIL = r"[A-Za-z0-9_.-]{0,40}"
_NOT_A_SECRET = (
    r"(?!\[REDACTED:"
    r"|\$\{?[A-Z_][A-Z0-9_]*\}?(?:[\s\"'\\]|$)"
    r"|(?:str|string|bool|int|number|none|null|true|false|undefined)\b)"
)
_VALUE = (
    rf"(?:\\([\"']){_NOT_A_SECRET}(?:(?!\\\3)[^\n])+\\\3"
    rf"|([\"']){_NOT_A_SECRET}(?:\\.|(?!\4)[^\\\n])+\4"
    rf"|(?![\"']\$|\\)[\"']?{_NOT_A_SECRET}[^\s\"'&]+)"
)

# Raise this when a rule is added, so that text stored earlier is redacted again.
REDACTION_VERSION = 2

# Passwords in prose. Removing a harmless word now and then is better than storing a password.
_PASSWORD_WORD = r"(?<![A-Za-z0-9_$./-])(?:password|passwd|passphrase|passcode|pwd)(?![A-Za-z0-9_])"
_PURPOSE = r"(?:\s+(?:for|of|on|in|to)\s+[^\n.:;,`\"']{1,40}?)?"
_NOT_A_PASSWORD = (
    r"(?!\[REDACTED:|[~/$]"
    r"|(?:not?|now|required|wrong|(?:in)?correct|(?:in)?valid|missing|empty|needed|set|stored|being"
    r"|the|an?|in|on|never|always|same|too|also|still|hashed|encrypted|expired|optional|mandatory"
    r"|different|saved|sent|used|only|at|given|provided|changed|reset|unknown|hidden|redacted|blank"
    r"|null|none|true|false|ok|okay|fine|weak|strong|protected|exposed|leaked|visible|hard-?coded"
    r"|your|my|our|their|his|her|this|that|it|what|where|asked|shown|plain|plaintext|here|there"
    r"|working|failing|str|string|bool|int|undefined)(?![A-Za-z0-9_@!#$%&*-]))"
)
_WORD = r"[^\s\"'`\\,;]{2,255}[^\s\"'`\\,;.:!?)]"
_MIXED_WORD = (
    rf"(?=[^\s\"'`\\,;]{{0,255}}(?:[0-9@!#$%&*]))(?=[^\s\"'`\\,;]{{0,255}}[A-Za-z]){_WORD}"
)
_FILE_NAME = r"(?![\w./-]{1,200}\.[a-z]{1,5}`)"

_SECRET_KEY = re.compile(_SECRET_WORD, re.IGNORECASE)


def _placeholder(kind: str) -> str:
    return f"[REDACTED:{kind}]"


def _whole(kind: str) -> Callable[[re.Match[str]], str]:
    return lambda _match: _placeholder(kind)


def _after_prefix(kind: str) -> Callable[[re.Match[str]], str]:
    return lambda match: match.group(1) + _placeholder(kind)


def _pair(match: re.Match[str]) -> str:
    return match.group(1) + match.group(2) + _placeholder("secret")


@dataclass(frozen=True, slots=True)
class _Rule:
    """hints are lowercase literals. A match always contains one, so text without any is skipped."""

    hints: tuple[str, ...]
    pattern: re.Pattern[str]
    replacement: Callable[[re.Match[str]], str]


# Order matters: specific formats run first so their placeholder names the vendor.
_RULES = (
    _Rule(
        ("-----begin ",),
        re.compile(
            r"-----BEGIN [A-Z0-9 ]{1,60}-----.*?(?:-----END [A-Z0-9 ]{1,60}-----|\Z)", re.DOTALL
        ),
        _whole("pem"),
    ),
    _Rule(("sk-ant-",), re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"), _whole("anthropic")),
    _Rule(
        ("sk-",),
        re.compile(r"\bsk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{16,}|[A-Za-z0-9]{20,})"),
        _whole("openai"),
    ),
    _Rule(
        ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
        re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}"),
        _whole("github"),
    ),
    _Rule(("akia", "asia"), re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), _whole("aws")),
    _Rule(
        ("xox", "xapp-"),
        re.compile(r"\b(?:xox[a-z]-|xapp-)[A-Za-z0-9-]{10,}"),
        _whole("slack"),
    ),
    _Rule(
        ("hooks.slack.com",),
        re.compile(r"(https://hooks\.slack\.com/(?:services|workflows)/)[A-Za-z0-9/_-]+"),
        _after_prefix("slack"),
    ),
    _Rule(
        ("eyj",),
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,4096}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"),
        _whole("jwt"),
    ),
    _Rule(
        ("authorization",),
        re.compile(
            r"(\bauthorization\\?[\"']?\s{0,8}[:=]\s{0,8}\\?[\"']?(?:(?:basic|bearer|token)\s+)?)"
            r"(?!\[REDACTED:|\$|(?:basic|bearer|token)\s)[^\s\"'\\]+",
            re.IGNORECASE,
        ),
        _after_prefix("authorization"),
    ),
    _Rule(
        ("bearer",),
        re.compile(r"(\bbearer\s{1,8})(?!\$)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
        _after_prefix("bearer"),
    ),
    _Rule(
        ("://",),
        re.compile(r"(://[^\s/:@\"']{0,128}:)(?!\$|\[REDACTED:)[^\s/@\"']{1,256}(?=@)"),
        _after_prefix("url"),
    ),
    _Rule(
        _SECRET_HINTS,
        re.compile(
            rf"({_SECRET_WORD}{_KEY_TAIL})"
            rf"(\\?[\"']?\s{{0,8}}(?::=|=>|=(?!=)|:(?!:))\s{{0,8}}){_VALUE}",
            re.IGNORECASE,
        ),
        _pair,
    ),
    _Rule(
        _SECRET_HINTS,
        re.compile(
            rf"(--[A-Za-z-]{{0,40}}{_SECRET_WORD}[A-Za-z-]{{0,40}})(\s{{1,8}}(?!-)){_VALUE}",
            re.IGNORECASE,
        ),
        _pair,
    ),
)


# Applied after _RULES. Each keeps group 1 and removes the rest of the match.
_PROSE_RULES = tuple(
    _Rule(hints, re.compile(pattern, re.IGNORECASE), _after_prefix("secret"))
    for hints, pattern in (
        (
            ("passw", "passphrase", "passcode", "pwd"),
            rf"({_PASSWORD_WORD}[^\n`]{{0,40}}?`)(?!\[REDACTED:){_FILE_NAME}[^`\n]{{3,128}}(?=`)",
        ),
        (
            ("passw", "passphrase", "passcode", "pwd"),
            rf"({_PASSWORD_WORD}{_PURPOSE}\s{{0,3}}(?:\b(?:is|was|to|as)\b|[:=])\s{{0,3}}[\"'])"
            rf"(?!\[REDACTED:)[^\"'\\\n]{{3,128}}(?=[\"'])",
        ),
        (
            ("passw", "passphrase", "passcode", "pwd"),
            rf"({_PASSWORD_WORD}{_PURPOSE}\s{{0,3}}(?:\b(?:is|was)\b|[:=])\s{{0,3}})"
            rf"{_NOT_A_PASSWORD}{_WORD}",
        ),
        (
            ("passw", "passphrase", "passcode"),
            rf"({_PASSWORD_WORD}\s{{1,3}}(?:(?:to|as)\s{{1,3}})?){_NOT_A_PASSWORD}{_MIXED_WORD}",
        ),
        (
            ("pass:", "pass=", "pw:", "pw="),
            rf"((?<![A-Za-z0-9_$./-])(?:pass|pw)[:=]\s{{0,3}}){_NOT_A_PASSWORD}{_MIXED_WORD}",
        ),
        (
            ("token is", "secret is", "key is"),
            r"(\b(?:token|secret|(?:api|access|private|secret)[ _-]?key) is\s{1,3})"
            r"(?=[^\s\"'`\\]{0,64}[0-9])(?=[^\s\"'`\\]{0,64}[A-Za-z])[^\s\"'`\\,;]{8,512}",
        ),
    )
)


def redact_text(text: str) -> str:
    lowered = text.lower()
    for rule in (*_RULES, *_PROSE_RULES):
        if any(hint in lowered for hint in rule.hints):
            text = rule.pattern.sub(rule.replacement, text)
    return text


def redact_value(value: JsonValue) -> JsonValue:
    """Redact every string inside a JSON value, and scalars stored under secret-looking keys."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {key: _redact_member(key, member) for key, member in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    return value


def _redact_member(key: str, value: JsonValue) -> JsonValue:
    is_scalar = isinstance(value, str | int | float) and not isinstance(value, bool)
    if is_scalar and value != "" and _SECRET_KEY.search(key):
        return _placeholder("secret")
    return redact_value(value)
