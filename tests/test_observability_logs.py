import importlib
import io
import json
import logging
from unittest.mock import MagicMock, patch

from src.main import DatadogStructuredJsonFormatter
from src.observability import clear_log_context, set_log_context

TP = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"


def _line(monkeypatch, msg="hello", extra=None, exc=False):
    monkeypatch.setenv("DD_SERVICE", "svc")
    monkeypatch.setenv("DD_ENV", "stg")
    monkeypatch.setenv("DD_VERSION", "9.9")
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(DatadogStructuredJsonFormatter())
    lg = logging.getLogger(f"t{id(buf)}")
    lg.propagate = False
    lg.setLevel(logging.INFO)
    lg.addHandler(h)
    if exc:
        try:
            raise ValueError("boom password=hunter2 cpf=123.456.789-09")
        except ValueError:
            lg.exception(msg, extra=extra)
    else:
        lg.info(msg, extra=extra)
    return json.loads(buf.getvalue())


def test_log_line_required_fields_and_no_pii(monkeypatch):
    set_log_context("tenant-1", TP)
    d = _line(
        monkeypatch,
        "user cpf=123.456.789-09 token=abc123",
        extra={"pdf_password": "s3cr3t", "nested": {"api_key": "K", "x": "card_number=4111111111111111"}},
        exc=True,
    )
    clear_log_context()
    assert d["service"] == "svc" and d["env"] == "stg" and d["version"] == "9.9"
    assert d["tenant_id"] == "tenant-1"
    assert d["trace_id"] == "a" * 32 and d["span_id"] == "b" * 16
    assert d["dd.trace_id"] == "a" * 32 and d["dd.span_id"] == "b" * 16
    assert d["traceparent"] == TP
    raw = json.dumps(d)
    for leak in ("123.456.789-09", "abc123", "s3cr3t", "hunter2", "4111111111111111", '"K"'):
        assert leak not in raw


def test_log_line_generates_trace_when_no_context(monkeypatch):
    clear_log_context()
    d = _line(monkeypatch)
    assert len(d["trace_id"]) == 32 and len(d["span_id"]) == 16 and d["tenant_id"] == ""


def _consume_and_publish(headers, payload):
    from src.adapter.out.kafka.categorized_producer import KafkaCategorizedEventProducer

    mod = importlib.import_module("src.adapter.in.kafka.statement_consumer")
    with patch("src.adapter.out.kafka.categorized_producer.Producer") as prod_cls:
        producer = KafkaCategorizedEventProducer()
        raw_producer = prod_cls.return_value
        pipeline = MagicMock()
        tx = MagicMock(tenant_id="t1", idempotency_key="k1")
        tx.categorization_source.value = "RULE"
        pipeline.categorize_transaction.side_effect = lambda _raw: (producer.publish_categorized(tx), tx)[1]
        with patch.object(mod, "Consumer"):
            consumer = mod.StatementRawExtractedConsumer("x", "g", pipeline)
        with patch.object(mod.RawTransaction, "model_validate", return_value=MagicMock()):
            consumer.handle_payload(json.dumps(payload).encode(), headers)
        return dict(raw_producer.produce.call_args.kwargs["headers"])


def test_traceparent_propagates_consumer_to_producer():
    tenant = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
    out = _consume_and_publish([("traceparent", TP.encode())], {"tenant_id": tenant})
    clear_log_context()
    assert out["traceparent"] == TP.encode()


def test_traceparent_from_metadata_trace_id_and_generated():
    tenant = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
    out = _consume_and_publish(None, {"metadata": {"tenant_id": tenant, "trace_id": "c" * 32}})
    assert out["traceparent"].decode().split("-")[1] == "c" * 32
    out2 = _consume_and_publish(None, {"tenant_id": tenant})
    clear_log_context()
    assert len(out2["traceparent"].decode().split("-")[1]) == 32


def test_nfce_extraction_and_ssrf_hardening():
    import pytest

    from src.observability import extract_nfce_access_key, validate_external_url_no_ssrf

    key = "35" + "1" * 42
    url = f"https://www.nfce.fazenda.sp.gov.br/qrcode?p={key}|2|1|1|ABCD"
    assert extract_nfce_access_key(url) == key
    assert extract_nfce_access_key(" ".join(key[i : i + 4] for i in range(0, 44, 4))) == key
    for bad in (
        f"http://www.sefaz.rs.gov.br/x?p={key}",
        f"https://evil.com/x?p={key}",
        f"https://www.sefaz.gov.br.evil.com/x?p={key}",
        f"https://evilgov.br/x?p={key}",
        "https://www.sefaz.rs.gov.br@evil.com/x",
        "https://user:pw@www.sefaz.rs.gov.br/x",
        "https://www.sefaz.rs.gov.br:8443/x",
        "https://10.0.0.5/x",
        "https://[::1]/x",
        "https://169.254.169.254/latest",
        "https://www.sefaz.rs.gov.br/x?p=123",
    ):
        with pytest.raises(ValueError):
            extract_nfce_access_key(bad)
    with pytest.raises(ValueError):
        validate_external_url_no_ssrf("file:///etc/passwd")
    with pytest.raises(ValueError):
        extract_nfce_access_key("1234")


def test_gemini_without_key_is_safe_low_confidence_and_key_not_logged(caplog):
    from src.adapter.out.gemini.gemini_classifier import (
        GeminiStructuredClassifierAdapter,
    )
    from src.domain.taxonomy import CategoryCode

    caplog.set_level(logging.DEBUG)
    res = GeminiStructuredClassifierAdapter(api_key="").classify_merchant("t", "X", "X", None, "1.0000")
    assert res.category_code == CategoryCode.SYS_UNCLASSIFIED and res.confidence == 0.0
    with patch("src.adapter.out.gemini.gemini_classifier.genai.Client"):
        GeminiStructuredClassifierAdapter(api_key="SUPER-SECRET-KEY-123")
    assert "SUPER-SECRET-KEY-123" not in caplog.text
