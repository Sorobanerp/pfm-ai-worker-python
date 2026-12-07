"""Zero-Trust security hardening & coverage tests (v2.0.1)."""

from __future__ import annotations

import base64
import importlib
import json
import logging
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from confluent_kafka import KafkaError

from src.adapter.out.kafka import credentials as creds_mod
from src.config import (
    _load_dotenv_if_local,
    build_confluent_kafka_auth_config,
    load_config,
)
from src.observability import (
    is_valid_tenant_uuid,
    mask_sensitive_pii,
    validate_tenant_access,
    validate_tenant_uuid,
)

lambda_mod = importlib.import_module("src.adapter.in.lambda_handler")
consumer_mod = importlib.import_module("src.adapter.in.kafka.statement_consumer")

TENANT_A = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
TENANT_B = "f1e2d3c4-b5a6-4c7d-8e9f-1a2b3c4d5e6f"


def _tx(tenant_id: str = TENANT_A, key: str = "idem-sec-0001") -> dict:
    return {
        "idempotency_key": key,
        "tenant_id": tenant_id,
        "statement_id": "stmt-sec-01",
        "card_last4": "4242",
        "transaction_date": "2026-12-01",
        "competence_date": "2026-12-01",
        "raw_description": "UBER *TRIP HELP.UBER.COM",
        "amount": "25.5000",
    }


def test_tenant_uuid_validation_and_lgpd_masking() -> None:
    assert is_valid_tenant_uuid(TENANT_A)
    assert not is_valid_tenant_uuid("")
    assert not is_valid_tenant_uuid("tenant-1")

    assert validate_tenant_uuid(f" {TENANT_A} ") == TENANT_A
    with pytest.raises(ValueError, match="tenant_id"):
        validate_tenant_uuid("not-a-uuid")

    assert validate_tenant_access(TENANT_A, None) == TENANT_A
    assert validate_tenant_access(TENANT_A, TENANT_A.upper()) == TENANT_A
    with pytest.raises(ValueError, match="Cross-tenant"):
        validate_tenant_access(TENANT_A, TENANT_B)

    masked = mask_sensitive_pii(
        "email alice@example.com cnpj 12.345.678/0001-90 Bearer tok.secret.123 cpf 111.222.333-44"
    )
    for leak in ("alice@example.com", "12.345.678/0001-90", "tok.secret.123", "111.222.333-44"):
        assert leak not in masked
    assert "[EMAIL_MASKED]" in masked
    assert "[CNPJ_MASKED]" in masked
    assert "Bearer [REDACTED]" in masked


def test_lambda_envelope_and_tenant_hardening() -> None:
    # Non-dict / empty envelopes rejected
    with pytest.raises(ValueError):
        lambda_mod._iter_payloads({})  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        lambda_mod._flatten_payload({})
    with pytest.raises(ValueError):
        lambda_mod._flatten_payload({"tenant_id": TENANT_A, "transactions": []})
    with pytest.raises(TypeError):
        lambda_mod._flatten_payload({"tenant_id": TENANT_A, "transactions": ["not-a-dict"]})

    # Invalid tenant_id rejected
    with pytest.raises(ValueError, match="tenant_id"):
        lambda_mod.handler(_tx(tenant_id="bad-tenant"))

    # Cross-tenant item inside batch rejected
    with pytest.raises(ValueError, match="Cross-tenant"):
        lambda_mod._flatten_payload(
            {
                "tenant_id": TENANT_A,
                "statement_id": "stmt-1",
                "transactions": [_tx(tenant_id=TENANT_B)],
            }
        )

    # SQS invalid record shapes rejected
    with pytest.raises(TypeError):
        lambda_mod._iter_payloads({"Records": ["bad"]})
    with pytest.raises(TypeError):
        lambda_mod._iter_payloads({"Records": [{"body": "[]"}]})

    # Dict payload pass-through
    assert lambda_mod._decode_record_payload({"a": 1}) == {"a": 1}


def test_lambda_normalize_bff_and_poison_pill_tolerance() -> None:
    bff = {
        "idempotency_key": "idem-bff-0001",
        "tenant_id": TENANT_A,
        "statement_id": "stmt-bff-01",
        "card_last_four": "9876",
        "transaction_date": "2026-12-02",
        "raw_description": "PADARIA CENTRAL",
        "amount": "19.9",
        "installment_number": 2,
        "total_installments": 3,
        "kind": "INSTALLMENT",
        "currency": "",
    }
    norm = lambda_mod._normalize_bff_event(bff)
    assert norm["competence_date"] == "2026-12-02"
    assert norm["card_last4"] == "9876"
    assert norm["installment_current"] == 2
    assert norm["installment_total"] == 3
    assert norm["transaction_type"] == "INSTALLMENT"
    assert "currency" not in norm

    # Competence date fills missing transaction_date & bad amount left for pydantic
    norm2 = lambda_mod._normalize_bff_event({"competence_date": "2026-12-02", "amount": "NaN-bad"})
    assert norm2["transaction_date"] == "2026-12-02"
    assert norm2["amount"] == "NaN-bad"

    # ESM tolerant path skips undecodable + invalid tenant + invalid pydantic items
    good_b64 = base64.b64encode(json.dumps(_tx(key="idem-esm-good")).encode()).decode()
    bad_tenant_b64 = base64.b64encode(json.dumps(_tx(tenant_id="bad")).encode()).decode()
    bad_amount_tx = _tx(key="idem-esm-badamt")
    bad_amount_tx["amount"] = "not-a-number"
    bad_amount_b64 = base64.b64encode(json.dumps(bad_amount_tx).encode()).decode()

    esm_event = {
        "records": {
            "topic-0": [
                {"value": good_b64},
                {"value": "not-json-at-all"},
                {"value": bad_tenant_b64},
                {"value": bad_amount_b64},
                "not-a-dict",
            ],
            "topic-1": "not-a-list",
        }
    }
    valid, skipped = lambda_mod._extract_raw_transactions_tolerant(esm_event)
    assert len(valid) == 1
    assert skipped == 2


def test_lambda_service_cache_error_and_formatter_exc_info(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bandit B101 replacement: explicit RuntimeError instead of assert
    monkeypatch.setattr(lambda_mod, "_CACHED_SERVICE", MagicMock())
    monkeypatch.setattr(lambda_mod, "_CACHED_COLLECTOR", None)
    with pytest.raises(RuntimeError, match="Cached event collector"):
        lambda_mod._get_service()

    # Reset cache so subsequent tests are clean
    monkeypatch.setattr(lambda_mod, "_CACHED_SERVICE", None)
    monkeypatch.setattr(lambda_mod, "_CACHED_COLLECTOR", None)

    # _JsonLogFormatter with exc_info
    fmt = lambda_mod._JsonLogFormatter()
    try:
        raise ValueError("boom cpf=111.222.333-44")
    except ValueError:
        import sys

        rec = logging.LogRecord("test", logging.ERROR, __file__, 1, "failed %s", ("111.222.333-44",), sys.exc_info())
    rendered = json.loads(fmt.format(rec))
    assert rendered["error.kind"] == "ValueError"
    assert "111.222.333-44" not in rendered["message"]


def test_lambda_kafka_publisher_llm_and_otel_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    # _get_kafka_publisher disabled
    monkeypatch.setattr(lambda_mod, "_KAFKA_INIT_DONE", False)
    monkeypatch.setattr(lambda_mod, "_CACHED_KAFKA", None)
    monkeypatch.setenv("KAFKA_PUBLISH_ENABLED", "false")
    assert lambda_mod._get_kafka_publisher() is None
    # Cached hit
    assert lambda_mod._get_kafka_publisher() is None

    # _get_kafka_publisher enabled with credentials
    monkeypatch.setattr(lambda_mod, "_KAFKA_INIT_DONE", False)
    monkeypatch.setattr(lambda_mod, "_CACHED_KAFKA", None)
    monkeypatch.setenv("KAFKA_PUBLISH_ENABLED", "true")
    fake_creds = creds_mod.KafkaCredentials("broker:9092", "u", "p")
    with (
        patch("src.adapter.out.kafka.credentials.load_kafka_credentials", return_value=fake_creds),
        patch("src.adapter.out.kafka.categorized_producer.KafkaCategorizedEventProducer") as prod_cls,
    ):
        pub = lambda_mod._get_kafka_publisher()
        assert pub is prod_cls.return_value

    # _build_llm_classifier with key (success and exception fallback)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with patch("src.adapter.out.gemini.gemini_classifier.GeminiStructuredClassifierAdapter") as gem_cls:
        assert lambda_mod._build_llm_classifier() is gem_cls.return_value
    with patch(
        "src.adapter.out.gemini.gemini_classifier.GeminiStructuredClassifierAdapter",
        side_effect=RuntimeError("sdk missing"),
    ):
        assert isinstance(lambda_mod._build_llm_classifier(), lambda_mod.FallbackLlmClassifier)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # handler with active otel_provider + flush
    fake_provider = MagicMock()
    fake_span = MagicMock()

    @contextmanager
    def _fake_span_ctx(*_a, **_kw):
        yield fake_span

    fake_tracer = MagicMock()
    fake_tracer.start_as_current_span.side_effect = _fake_span_ctx
    downstream = MagicMock()

    monkeypatch.setattr(lambda_mod, "_OTEL_INIT_DONE", True)
    monkeypatch.setattr(lambda_mod, "_OTEL_PROVIDER", fake_provider)
    with patch("opentelemetry.trace.get_tracer", return_value=fake_tracer, create=True):
        res = lambda_mod.handler(_tx(key="idem-otel-001"), publisher=downstream)
    assert res["statusCode"] == 200
    assert res["published"] is True
    downstream.flush.assert_called_once()
    fake_provider.force_flush.assert_called_once()

    monkeypatch.setattr(lambda_mod, "_OTEL_PROVIDER", None)


def test_credentials_and_config_coverage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    creds = creds_mod.KafkaCredentials("b:9092", "user", "pass", "SCRAM-SHA-512")
    cfg = creds.confluent_config()
    assert cfg["security.protocol"] == "SASL_SSL"
    assert cfg["sasl.mechanisms"] == "SCRAM-SHA-512"

    # parse_credentials_secret
    parsed = creds_mod.parse_credentials_secret(
        json.dumps({"KAFKA_BROKER": "b:9092", "KAFKA_USERNAME": "u", "KAFKA_PASSWORD": "p"})
    )
    assert parsed is not None and parsed.bootstrap_servers == "b:9092"
    assert creds_mod.parse_credentials_secret(json.dumps({"KAFKA_BROKER": "b:9092"})) is None

    # load_kafka_credentials via env & cache
    creds_mod._CACHE.clear()
    monkeypatch.setenv("KAFKA_BROKER", "env-b:9092")
    monkeypatch.setenv("KAFKA_USERNAME", "env-u")
    monkeypatch.setenv("KAFKA_PASSWORD", "env-p")
    loaded = creds_mod.load_kafka_credentials()
    assert loaded is not None and loaded.bootstrap_servers == "env-b:9092"
    assert creds_mod.load_kafka_credentials() is loaded

    # load_kafka_credentials via Secrets Manager client
    creds_mod._CACHE.clear()
    monkeypatch.delenv("KAFKA_BROKER", raising=False)
    monkeypatch.delenv("KAFKA_USERNAME", raising=False)
    monkeypatch.delenv("KAFKA_PASSWORD", raising=False)
    monkeypatch.setenv("KAFKA_CREDENTIAL_ARN", "arn:aws:secretsmanager:us-east-1:123:secret:kafka")
    fake_sm = MagicMock()
    fake_sm.get_secret_value.return_value = {
        "SecretString": json.dumps({"bootstrap_servers": "sm:9092", "username": "smu", "password": "smp"})
    }
    sm_loaded = creds_mod.load_kafka_credentials(secrets_client=fake_sm)
    assert sm_loaded is not None and sm_loaded.bootstrap_servers == "sm:9092"

    # load_optional_secret_string
    assert creds_mod.load_optional_secret_string("") == ""
    fake_sm.get_secret_value.return_value = {"SecretString": "  secret-val  "}
    assert creds_mod.load_optional_secret_string("arn:test", secrets_client=fake_sm) == "secret-val"
    fake_sm.get_secret_value.side_effect = RuntimeError("denied")
    assert creds_mod.load_optional_secret_string("arn:test", secrets_client=fake_sm) == ""

    # _load_dotenv_if_local + load_config(local) + build_confluent_kafka_auth_config
    env_file = tmp_path / ".env.local"
    env_file.write_text("# comment\n\nBADLINE\nTEST_PY_DOTENV='hello'\n", encoding="utf-8")
    monkeypatch.delenv("TEST_PY_DOTENV", raising=False)
    _load_dotenv_if_local(str(env_file))
    assert load_config().kafka_group_id == "pfm-ai-worker-group"
    _load_dotenv_if_local(str(tmp_path / "missing.env"))

    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("KAFKA_USERNAME", "u1")
    monkeypatch.setenv("KAFKA_PASSWORD", "p1")
    local_cfg = load_config()
    assert local_cfg.kafka_security_protocol == "SASL_SSL"
    auth_cfg = build_confluent_kafka_auth_config()
    assert auth_cfg["sasl.username"] == "u1"


def test_statement_consumer_hardening_and_error_paths() -> None:
    mock_pipeline = MagicMock()
    with patch("src.adapter.in.kafka.statement_consumer.Consumer") as mock_cons_cls:
        mock_consumer = MagicMock()
        mock_cons_cls.return_value = mock_consumer
        consumer = consumer_mod.StatementRawExtractedConsumer("localhost:9092", "grp", mock_pipeline)

        # Reject non-dict envelope, invalid tenant UUID, and cross-tenant mismatch
        with pytest.raises(ValueError):
            consumer.handle_payload("[]")
        with pytest.raises(ValueError, match="tenant_id"):
            consumer.handle_payload(json.dumps(_tx(tenant_id="bad")))
        with pytest.raises(ValueError, match="Cross-tenant"):
            consumer.handle_payload(
                json.dumps(_tx(tenant_id=TENANT_B)),
                headers=[("tenant_id", TENANT_A.encode())],
            )

        # _normalize_event_dict missing competence_date + invalid amount
        norm = consumer._normalize_event_dict({"transaction_date": "2026-12-01", "amount": "bad-amt"})
        assert norm["competence_date"] == "2026-12-01"
        assert norm["amount"] == "bad-amt"

        # poll_once: None, KafkaError (non-EOF), and malformed message -> committed & skipped
        mock_consumer.poll.return_value = None
        assert consumer.poll_once() == []

        err_msg = MagicMock()
        err_obj = MagicMock()
        err_obj.code.return_value = KafkaError._TIMED_OUT
        err_msg.error.return_value = err_obj
        mock_consumer.poll.return_value = err_msg
        assert consumer.poll_once() == []

        bad_msg = MagicMock()
        bad_msg.error.return_value = None
        bad_msg.value.return_value = b'{"tenant_id": "invalid"}'
        bad_msg.headers.return_value = []
        mock_consumer.poll.return_value = bad_msg
        assert consumer.poll_once() == []
        assert mock_consumer.commit.called
