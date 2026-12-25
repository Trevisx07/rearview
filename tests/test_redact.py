import time

import pytest

from rearview.jsontypes import JsonValue
from rearview.redact import redact_text, redact_value

# Assembled at runtime so that secret scanners do not flag this file.
ALNUM = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"
JWT = ".".join(("eyJ" + ALNUM[:20], "eyJ" + ALNUM[:24], ALNUM))
PEM = f"-----BEGIN RSA PRIVATE KEY-----\n{ALNUM}\n{ALNUM}\n-----END RSA PRIVATE KEY-----"
OPEN_PEM = f"-----BEGIN PRIVATE KEY-----\n{ALNUM}\n{ALNUM}"


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        pytest.param("key sk-ant-" + "api03-" + ALNUM, ALNUM, id="anthropic"),
        pytest.param("key sk-" + ALNUM, ALNUM, id="openai-legacy"),
        pytest.param("key sk-" + "proj-" + ALNUM, ALNUM, id="openai-project"),
        pytest.param("ghp_" + ALNUM, ALNUM, id="github-classic"),
        pytest.param("github_" + "pat_" + ALNUM, ALNUM, id="github-fine-grained"),
        pytest.param("id AK" + "IAABCDEFGHIJKLMNOP", "ABCDEFGHIJKLMNOP", id="aws-access-key-id"),
        pytest.param("xox" + "b-1234567890-" + ALNUM, ALNUM, id="slack-bot"),
        pytest.param("xapp" + "-1-" + ALNUM, ALNUM, id="slack-app"),
        pytest.param(
            "https://hooks.slack.com/" + "services/T000/B000/" + ALNUM, ALNUM, id="slack-webhook"
        ),
        pytest.param("Authorization: Bearer " + ALNUM, ALNUM, id="bearer-header"),
        pytest.param("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz", id="basic-header"),
        pytest.param('curl -H "authorization: ' + ALNUM + '"', ALNUM, id="bare-auth-header"),
        pytest.param("bearer " + ALNUM, ALNUM, id="bearer-lowercase"),
        pytest.param("cookie " + JWT, ALNUM[:20], id="jwt"),
        pytest.param("before\n" + PEM + "\nafter", ALNUM, id="pem"),
        pytest.param(OPEN_PEM, ALNUM, id="pem-cut-off"),
        pytest.param(PEM.replace("\n", "\\n"), ALNUM, id="pem-with-escaped-newlines"),
        pytest.param("postgres://app:hunter2x@db/prod", "hunter2x", id="url-password"),
        pytest.param("DB_PASSWORD=hunter2", "hunter2", id="env-pair"),
        pytest.param("export AWS_SECRET_ACCESS_KEY=" + ALNUM, ALNUM, id="aws-secret"),
        pytest.param("SECRET_KEY_BASE: 'two words'", "two words", id="quoted-with-space"),
        pytest.param('{"client_secret": "a\\"hunter2"}', "hunter2", id="json-escaped-quote"),
        pytest.param('{\\"password\\": \\"hunter2 x\\"}', "hunter2", id="doubly-escaped-json"),
        pytest.param('password="hunter2', "hunter2", id="unclosed-quote"),
        pytest.param("tool --api-key hunter2", "hunter2", id="flag-with-space"),
        pytest.param("tool --token=hunter2", "hunter2", id="flag-with-equals"),
        pytest.param("apiKey := hunter2", "hunter2", id="camel-case"),
    ],
)
def test_secrets_are_removed(text: str, secret: str) -> None:
    redacted = redact_text(text)
    assert secret not in redacted
    assert "[REDACTED:" in redacted


@pytest.mark.parametrize(
    "text",
    [
        "use pnpm, not npm",
        "max_tokens=4096",
        "tokens: 1500",
        "if token == expected:",
        "def login(password: str) -> None",
        "API_KEY=$API_KEY",
        'TOKEN="${GITHUB_TOKEN}"',
        "git checkout 4f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
        "the bearer of news",
        "http://localhost:8080/path",
        "sk-learn is fine",
    ],
)
def test_ordinary_text_is_untouched(text: str) -> None:
    assert redact_text(text) == text


def test_text_around_a_secret_survives() -> None:
    assert redact_text(f"before\n{PEM}\nafter") == "before\n[REDACTED:pem]\nafter"


def test_redaction_is_idempotent() -> None:
    once = redact_text(f"DB_PASSWORD=hunter2 {PEM} --token abcdef Authorization: Bearer {ALNUM}")
    assert redact_text(once) == once


def test_nested_values_are_redacted_by_key_and_by_content() -> None:
    value: JsonValue = {
        "env": {"password": "hunter2", "pin_token": 123456, "user": "sam"},
        "args": ["--verbose", "ghp_" + ALNUM],
        "count": 3,
    }
    assert redact_value(value) == {
        "env": {
            "password": "[REDACTED:secret]",
            "pin_token": "[REDACTED:secret]",
            "user": "sam",
        },
        "args": ["--verbose", "[REDACTED:github]"],
        "count": 3,
    }


@pytest.mark.parametrize("chunk", ["a", "eyJ-", "token", "://", "-----BEGIN A-----", "sk-", '="'])
def test_hostile_input_is_processed_quickly(chunk: str) -> None:
    text = chunk * (400_000 // len(chunk))
    started = time.perf_counter()
    redact_text(text)
    assert time.perf_counter() - started < 2
