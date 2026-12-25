from collections.abc import Mapping

from rearview.config import MAX_PAYLOAD_BYTES
from rearview.payload import build_payload, fingerprint


def size(fields: Mapping[str, str]) -> int:
    return sum(len(value.encode()) for value in fields.values())


def test_small_payload_is_kept_whole() -> None:
    payload = build_payload({"text": "use pnpm", "missing": None})
    assert payload.fields == {"text": "use pnpm"}
    assert payload.truncated is False


def test_structured_values_become_canonical_json() -> None:
    payload = build_payload({"input": {"b": 1, "a": "é"}})
    assert payload.fields == {"input": '{"a": "é", "b": 1}'}


def test_large_payload_is_capped_and_marked() -> None:
    payload = build_payload({"output": "start " + "word " * 20_000 + " end"})
    assert payload.truncated is True
    assert size(payload.fields) <= MAX_PAYLOAD_BYTES
    assert "[truncated " in payload.fields["output"]
    assert payload.fields["output"].startswith("start ")
    assert payload.fields["output"].endswith(" end")


def test_small_fields_survive_next_to_a_large_one() -> None:
    payload = build_payload({"output": "word " * 20_000, "input": "pnpm test"})
    assert payload.fields["input"] == "pnpm test"
    assert size(payload.fields) <= MAX_PAYLOAD_BYTES


def test_cap_counts_bytes_for_multibyte_text() -> None:
    payload = build_payload({"text": "é" * MAX_PAYLOAD_BYTES})
    assert size(payload.fields) <= MAX_PAYLOAD_BYTES


def test_secret_straddling_the_cut_is_not_leaked() -> None:
    secret = "ghp_" + "Z" * 36
    for offset in range(0, 80, 7):
        head = "x" * (MAX_PAYLOAD_BYTES // 2 - 40 + offset)
        payload = build_payload({"text": f"{head} {secret} " + "y " * 25_000})
        assert "ZZZ" not in payload.fields["text"]


def test_embedded_binary_is_dropped() -> None:
    payload = build_payload({"output": {"file": {"base64": "iVBORw0KGgo" * 1000}}})
    assert "iVBOR" not in payload.fields["output"]
    assert payload.truncated is True


def test_fingerprint_ignores_key_order_and_hides_secrets() -> None:
    assert fingerprint({"a": 1, "b": 2}) == fingerprint({"b": 2, "a": 1})
    assert fingerprint({"a": 1}) != fingerprint({"a": 2})
    assert fingerprint({"password": "one"}) == fingerprint({"password": "two"})
