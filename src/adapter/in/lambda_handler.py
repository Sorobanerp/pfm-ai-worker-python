"""AWS Lambda Arm64 Serverless Entrypoint (ADR-009).

Zero direct PostgreSQL connections: operates exclusively via hexagonal ports,
reading event batches (Kafka/Upstash Event Source, SQS, or direct invocation)
and publishing categorized events to `tx.categorized` or returning them for gRPC delivery.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import sys
from decimal import Decimal, InvalidOperation
from typing import Any

from src.application.pipeline_service import ThreeLayerCategorizationService
from src.application.ports import (
    CategorizedEventPublisherPort,
    LlmClassificationResponse,
    LlmClassifierPort,
    TenantRuleRepositoryPort,
)
from src.domain.models import CategorizedTransaction, LearnedRule, RawTransaction
from src.domain.taxonomy import CategoryCode, CategoryGroup
from src.observability import (
    clear_log_context,
    mask_sensitive_pii,
    set_log_context,
    traceparent_from_trace_id,
    validate_tenant_access,
    validate_tenant_uuid,
)

logger = logging.getLogger(__name__)


class InMemoryZeroDbRuleRepository(TenantRuleRepositoryPort):
    """ADR-009 compliant rule repository: zero PostgreSQL/SQL connections inside Lambda."""

    def __init__(self) -> None:
        self._rules: dict[tuple[str, str], LearnedRule] = {}

    def find_matching_rule(self, tenant_id: str, merchant_clean: str) -> LearnedRule | None:
        return self._rules.get((tenant_id, merchant_clean))

    def upsert_learned_rule(self, rule: LearnedRule) -> LearnedRule:
        self._rules[(rule.tenant_id, rule.merchant_pattern)] = rule
        return rule


class FallbackLlmClassifier(LlmClassifierPort):
    """Graceful degradation LLM adapter when external LLM key is absent or in offline mode."""

    def classify_merchant(
        self,
        tenant_id: str,
        raw_description: str,
        merchant_clean: str,
        city: str | None,
        amount_str: str,
    ) -> LlmClassificationResponse:
        return LlmClassificationResponse(
            category_group=CategoryGroup.SYSTEM_CONTROL,
            category_code=CategoryCode.SYS_UNCLASSIFIED,
            merchant_clean=merchant_clean or "UNKNOWN",
            confidence=0.50,
            reasoning="Serverless fallback without external LLM call",
        )


class CollectingEventPublisher(CategorizedEventPublisherPort):
    """Collects categorized transactions for `tx.categorized` Kafka or gRPC forwarding."""

    def __init__(self, downstream_publisher: CategorizedEventPublisherPort | None = None) -> None:
        self._downstream = downstream_publisher
        self.published: list[CategorizedTransaction] = []

    def publish_categorized(self, tx: CategorizedTransaction) -> None:
        self.published.append(tx)
        if self._downstream is not None:
            self._downstream.publish_categorized(tx)


def _decode_record_payload(raw_value: Any) -> dict[str, Any]:
    if isinstance(raw_value, dict):
        return raw_value
    if isinstance(raw_value, str):
        try:
            decoded = base64.b64decode(raw_value, validate=True).decode("utf-8")
            return json.loads(decoded)
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            return json.loads(raw_value)
    raise ValueError(f"Unsupported event payload type: {type(raw_value).__name__}")


def _normalize_bff_event(item: dict[str, Any]) -> dict[str, Any]:
    """Maps the BFF Go `StatementExtractedKafkaEvent` (flat, one transaction per record) to `RawTransaction`.

    BFF fields: tenant_id, idempotency_key, statement_id, card_last_four, transaction_date, raw_description,
    merchant_normalized, amount (fixed-4 string), currency, installment_number, total_installments, kind,
    occurred_at, trace_id, traceparent. Legacy RawTransaction-shaped payloads pass through unchanged.
    """
    out = dict(item)
    if not out.get("competence_date") and out.get("transaction_date"):
        out["competence_date"] = out["transaction_date"]
    if not out.get("transaction_date") and out.get("competence_date"):
        out["transaction_date"] = out["competence_date"]
    if not out.get("card_last4"):
        last = str(out.get("card_last_four") or "").strip()
        out["card_last4"] = last[-4:] if len(last) >= 4 else "0000"
    if "installment_current" not in out and "installment_number" in out:
        out["installment_current"] = max(1, int(out["installment_number"] or 1))
    if "installment_total" not in out and "total_installments" in out:
        out["installment_total"] = max(1, int(out["total_installments"] or 1))
    if out.get("kind") and "transaction_type" not in out:
        out["transaction_type"] = str(out["kind"])
    if not out.get("currency"):
        out.pop("currency", None)
    if "amount" in out:
        try:
            out["amount"] = Decimal(str(out["amount"])).quantize(Decimal("0.0001"))
        except (InvalidOperation, ValueError):
            pass  # left as-is: pydantic validation rejects it and the record is skipped
    return out


def _flatten_payload(data: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not data:
        raise ValueError("Invalid event envelope: payload must be a non-empty JSON object")
    if "transactions" in data:
        if not isinstance(data["transactions"], list) or not data["transactions"]:
            raise ValueError("Invalid event envelope: 'transactions' must be a non-empty list")
        envelope_tenant = validate_tenant_uuid(data.get("tenant_id"))
        base = {
            "tenant_id": envelope_tenant,
            "statement_id": data.get("statement_id", ""),
            "card_last4": data.get("card_last4", "0000"),
            "competence_date": data.get("competence_date"),
        }
        items: list[dict[str, Any]] = []
        for tx in data["transactions"]:
            if not isinstance(tx, dict):
                raise TypeError("Invalid transaction item in batch envelope")
            tx_tenant = validate_tenant_access(envelope_tenant, tx.get("tenant_id"))
            normalized = _normalize_bff_event({**base, **tx, "tenant_id": tx_tenant})
            items.append(normalized)
        return items
    validated_tenant = validate_tenant_uuid(data.get("tenant_id"))
    normalized_single = _normalize_bff_event({**data, "tenant_id": validated_tenant})
    return [normalized_single]


def _iter_payloads(event: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(event, dict) or not event:
        raise ValueError("Invalid Lambda event envelope: expected non-empty dict")
    payloads: list[dict[str, Any]] = []
    # 1. Kafka Event Source Mapping, self-managed (`records`: { "topic-partition": [ { "value": b64 } ] })
    if "records" in event and isinstance(event["records"], dict):
        for partition_records in event["records"].values():
            if not isinstance(partition_records, list):
                continue
            for rec in partition_records:
                if not isinstance(rec, dict):
                    continue
                try:
                    decoded = _decode_record_payload(rec.get("value", "{}"))
                    if isinstance(decoded, dict):
                        payloads.append(decoded)
                except (ValueError, TypeError) as exc:
                    logger.warning("skipping undecodable record: %s", type(exc).__name__)
    # 2. AWS SQS Event (`Records`: [ { "body": "..." } ])
    elif "Records" in event and isinstance(event["Records"], list):
        for rec in event["Records"]:
            if not isinstance(rec, dict):
                raise TypeError("Invalid SQS record envelope")
            decoded = _decode_record_payload(rec.get("body", "{}"))
            if not isinstance(decoded, dict):
                raise TypeError("Invalid SQS record body: expected JSON object")
            payloads.append(decoded)
    # 3. Direct invocation (single tx or batch `transactions`)
    else:
        payloads.append(event)
    return payloads


def _extract_raw_transactions(event: dict[str, Any]) -> list[RawTransaction]:
    """Strict extraction (raises on invalid items). Used by direct/SQS paths and tests."""
    items: list[dict[str, Any]] = []
    for payload in _iter_payloads(event):
        items.extend(_flatten_payload(payload))
    return [RawTransaction.model_validate(item) for item in items]


def _extract_raw_transactions_tolerant(event: dict[str, Any]) -> tuple[list[RawTransaction], int]:
    """Poison-pill safe extraction for ESM batches: invalid records are counted and skipped (never retried forever)."""
    valid: list[RawTransaction] = []
    skipped = 0
    for payload in _iter_payloads(event):
        try:
            items = _flatten_payload(payload)
        except (ValueError, TypeError, KeyError):
            skipped += 1
            continue
        for item in items:
            try:
                valid.append(RawTransaction.model_validate(item))
            except ValueError:
                skipped += 1
                logger.warning("skipping invalid statement event (validation failed)")
    return valid, skipped


class _JsonLogFormatter(logging.Formatter):
    """Structured JSON logs (Datadog Unified Service Tagging) with PII masking; stdout only (no CloudWatch)."""

    def format(self, record: logging.LogRecord) -> str:
        from src.observability import current_tenant_id, current_traceparent

        tp = current_traceparent()
        parts = tp.split("-")
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": mask_sensitive_pii(record.getMessage()),
            "service": os.getenv("DD_SERVICE", "pfm-ai-worker-python"),
            "env": os.getenv("DD_ENV", os.getenv("APP_ENV", "dev")),
            "version": os.getenv("DD_VERSION", "dev"),
            "dd.trace_id": parts[1] if len(parts) > 2 else "",
            "dd.span_id": parts[2] if len(parts) > 2 else "",
            "tenant_id": current_tenant_id(),
        }
        if record.exc_info:
            payload["error.kind"] = record.exc_info[0].__name__ if record.exc_info[0] else ""
        return json.dumps(payload)


_LOGGING_READY = False


def _configure_logging() -> None:
    global _LOGGING_READY
    if _LOGGING_READY:
        return
    root = logging.getLogger()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonLogFormatter())
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    _LOGGING_READY = True


_CACHED_SERVICE: ThreeLayerCategorizationService | None = None
_CACHED_COLLECTOR: CollectingEventPublisher | None = None
_CACHED_KAFKA: Any = None
_KAFKA_INIT_DONE = False


def _get_kafka_publisher() -> Any:
    """Cold-start Kafka producer (cached). Returns None when Kafka is not configured/disabled."""
    global _CACHED_KAFKA, _KAFKA_INIT_DONE
    if _KAFKA_INIT_DONE:
        return _CACHED_KAFKA
    _KAFKA_INIT_DONE = True
    if os.getenv("KAFKA_PUBLISH_ENABLED", "true").strip().lower() != "true":
        return None
    from src.adapter.out.kafka.credentials import load_kafka_credentials

    creds = load_kafka_credentials()
    if creds is None:
        logger.warning("Kafka credentials not configured; results are returned but not published")
        return None
    from src.adapter.out.kafka.categorized_producer import KafkaCategorizedEventProducer

    _CACHED_KAFKA = KafkaCategorizedEventProducer(
        bootstrap_servers=creds.bootstrap_servers,
        topic=os.getenv("TX_CATEGORIZED_TOPIC", "tx.categorized"),
        auth_config=creds.confluent_config(),
    )
    logger.info("Kafka producer initialised for topic %s", os.getenv("TX_CATEGORIZED_TOPIC", "tx.categorized"))
    return _CACHED_KAFKA


def _build_llm_classifier() -> LlmClassifierPort:
    """Layer 3: Gemini only when a non-empty key secret exists AND the SDK is packaged; else safe fallback."""
    from src.adapter.out.kafka.credentials import load_optional_secret_string

    key = os.getenv("GEMINI_API_KEY", "").strip() or load_optional_secret_string(
        os.getenv("GEMINI_API_KEY_SECRET_ARN", "")
    )
    if key:
        try:
            from src.adapter.out.gemini.gemini_classifier import (
                GeminiStructuredClassifierAdapter,
            )

            return GeminiStructuredClassifierAdapter(api_key=key)  # type: ignore[return-value]
        except Exception:  # noqa: BLE001
            logger.warning("Gemini adapter unavailable; Layer 3 uses SYS_UNCLASSIFIED fallback")
    return FallbackLlmClassifier()


def _get_service(
    publisher: CategorizedEventPublisherPort | None = None,
    llm_classifier: LlmClassifierPort | None = None,
) -> tuple[ThreeLayerCategorizationService, CollectingEventPublisher]:
    global _CACHED_SERVICE, _CACHED_COLLECTOR
    if publisher is not None or llm_classifier is not None or _CACHED_SERVICE is None:
        use_default = publisher is None and llm_classifier is None
        downstream = publisher if publisher is not None else (_get_kafka_publisher() if use_default else None)
        collector = CollectingEventPublisher(downstream_publisher=downstream)
        service = ThreeLayerCategorizationService(
            rule_repository=InMemoryZeroDbRuleRepository(),
            llm_classifier=llm_classifier or (_build_llm_classifier() if use_default else FallbackLlmClassifier()),
            event_publisher=collector,
        )
        if use_default:
            _CACHED_SERVICE = service
            _CACHED_COLLECTOR = collector
        return service, collector
    if _CACHED_COLLECTOR is None:
        raise RuntimeError("Cached event collector is not initialized")
    _CACHED_COLLECTOR.published.clear()
    return _CACHED_SERVICE, _CACHED_COLLECTOR


_OTEL_PROVIDER: Any = None
_OTEL_INIT_DONE = False


def _get_otel_provider() -> Any:
    """Cold-start OpenTelemetry TracerProvider exporting OTLP/HTTP to Grafana Cloud Tempo."""
    global _OTEL_PROVIDER, _OTEL_INIT_DONE
    if _OTEL_INIT_DONE:
        return _OTEL_PROVIDER
    _OTEL_INIT_DONE = True
    try:
        import urllib.parse

        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        from src.adapter.out.kafka.credentials import load_optional_secret_string

        ep = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        hdr_raw = os.getenv("OTEL_EXPORTER_OTLP_HEADERS", "").strip()
        secret_arn = os.getenv("OTEL_CREDENTIAL_ARN", "").strip()
        if (not ep or not hdr_raw) and secret_arn:
            raw_json = load_optional_secret_string(secret_arn)
            if raw_json:
                parsed = json.loads(raw_json)
                ep = ep or str(parsed.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")).strip()
                hdr_raw = hdr_raw or str(parsed.get("OTEL_EXPORTER_OTLP_HEADERS", "")).strip()
        if not ep or "otel-collector.pfm.internal" in ep:
            return None

        ep = ep.rstrip("/")
        if not ep.endswith("/v1/traces"):
            ep = ep + "/v1/traces"

        headers: dict[str, str] = {}
        for part in hdr_raw.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                headers[k.strip()] = urllib.parse.unquote(v.strip())

        resource = Resource.create(
            {
                "service.name": os.getenv("OTEL_SERVICE_NAME", "pfm-ai-worker-python"),
                "deployment.environment": os.getenv("APP_ENV", "dev"),
                "service.version": os.getenv("APP_VERSION", "dev-v1"),
            }
        )
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=ep, headers=headers)))
        trace.set_tracer_provider(provider)
        _OTEL_PROVIDER = provider
    except Exception:  # noqa: BLE001
        _OTEL_PROVIDER = None
    return _OTEL_PROVIDER


def handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    publisher: CategorizedEventPublisherPort | None = None,
    llm_classifier: LlmClassifierPort | None = None,
) -> dict[str, Any]:
    """AWS Lambda Arm64 handler (ADR-009): categorizes and publishes to `tx.categorized` (no PostgreSQL)."""
    _configure_logging()
    otel_provider = _get_otel_provider()
    service, collector = _get_service(publisher=publisher, llm_classifier=llm_classifier)
    is_esm = isinstance(event, dict) and isinstance(event.get("records"), dict)
    if is_esm:
        raw_transactions, skipped = _extract_raw_transactions_tolerant(event)
    else:
        raw_transactions, skipped = _extract_raw_transactions(event), 0

    first_tenant = raw_transactions[0].tenant_id if raw_transactions else ""
    meta_trace = event.get("traceparent") if isinstance(event, dict) else None
    if not meta_trace and isinstance(event, dict):
        meta_trace = traceparent_from_trace_id(event.get("trace_id"))
    set_log_context(first_tenant, meta_trace)

    try:
        span_ctx = None
        tracer = None
        if otel_provider is not None:
            try:
                from opentelemetry import trace as otel_trace
                from opentelemetry.trace.propagation.tracecontext import (
                    TraceContextTextMapPropagator,
                )

                from src.observability import current_traceparent

                tracer = otel_trace.get_tracer("pfm-ai-worker-python")
                parent_ctx = TraceContextTextMapPropagator().extract({"traceparent": current_traceparent()})
                span_ctx = tracer.start_as_current_span("kafka.consume statement.raw.extracted", context=parent_ctx)
            except Exception:  # noqa: BLE001
                span_ctx = None

        if span_ctx is not None:
            with span_ctx as span:
                span.set_attribute("pfm.batch.size", len(raw_transactions))
                categorized = [service.categorize_transaction(tx) for tx in raw_transactions]
                downstream = getattr(collector, "_downstream", None)
                flush = getattr(downstream, "flush", None)
                if callable(flush):
                    flush()
                span.set_attribute("pfm.batch.processed", len(categorized))
        else:
            categorized = [service.categorize_transaction(tx) for tx in raw_transactions]
            downstream = getattr(collector, "_downstream", None)
            flush = getattr(downstream, "flush", None)
            if callable(flush):
                flush()  # raises KafkaPublishError => Lambda fails => ESM retries (consumer dedupes by idempotency_key)

        if otel_provider is not None:
            try:
                otel_provider.force_flush(timeout_millis=5000)
            except Exception:  # noqa: BLE001
                logger.debug("OTel force_flush skipped during Lambda teardown")

        logger.info(
            "batch processed | processed=%d skipped=%d published=%s",
            len(categorized),
            skipped,
            callable(flush),
        )
        return {
            "statusCode": 200,
            "topic": os.getenv("TX_CATEGORIZED_TOPIC", "tx.categorized"),
            "processedCount": len(categorized),
            "skippedCount": skipped,
            "published": callable(flush),
            "events": [tx.model_dump(mode="json") for tx in collector.published],
        }
    finally:
        clear_log_context()
