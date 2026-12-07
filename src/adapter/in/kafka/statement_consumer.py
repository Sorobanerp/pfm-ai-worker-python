"""Kafka Consumer for topic `statement.raw.extracted`."""

import json
import logging
from typing import Any

from confluent_kafka import Consumer, KafkaError

from src.application.pipeline_service import ThreeLayerCategorizationService
from src.config import build_confluent_kafka_auth_config
from src.domain.models import CategorizedTransaction, RawTransaction
from src.observability import (
    clear_log_context,
    mask_sensitive_pii,
    set_log_context,
    traceparent_from_trace_id,
    validate_tenant_access,
    validate_tenant_uuid,
)

logger = logging.getLogger(__name__)

RAW_EXTRACTED_TOPIC = "statement.raw.extracted"


class StatementRawExtractedConsumer:
    """Consumes raw extracted transactions from `statement.raw.extracted` and invokes the 3-layer pipeline."""

    def __init__(
        self,
        bootstrap_servers: str,
        group_id: str,
        pipeline_service: ThreeLayerCategorizationService,
        topic: str = RAW_EXTRACTED_TOPIC,
    ) -> None:
        self._pipeline_service = pipeline_service
        self._topic = topic
        self._consumer = Consumer(
            {
                "bootstrap.servers": bootstrap_servers,
                "group.id": group_id,
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
                **build_confluent_kafka_auth_config(),
            }
        )

    @staticmethod
    def _header(headers: Any, name: str) -> str | None:
        for k, v in headers or []:
            if k == name and v is not None:
                return v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
        return None

    def handle_payload(
        self, payload_bytes: bytes | str, headers: Any = None
    ) -> list[CategorizedTransaction]:
        """Parse a single/batch event, bind tenant_id + traceparent log/trace context, process each item."""
        data: Any = (
            json.loads(payload_bytes.decode("utf-8"))
            if isinstance(payload_bytes, bytes)
            else json.loads(payload_bytes)
        )
        if not isinstance(data, dict) or not data:
            raise ValueError("Invalid Kafka event envelope: expected non-empty JSON object")
        meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        header_tenant = self._header(headers, "tenant_id")
        body_tenant = data.get("tenant_id") or meta.get("tenant_id")
        if header_tenant:
            validated_tenant = validate_tenant_access(header_tenant, body_tenant)
        else:
            validated_tenant = validate_tenant_uuid(body_tenant)
        traceparent = self._header(headers, "traceparent") or traceparent_from_trace_id(
            meta.get("trace_id") or data.get("trace_id")
        )
        set_log_context(validated_tenant, traceparent)

        # Support both single transaction payload and batch statement payload with `transactions` list
        if "transactions" in data and isinstance(data["transactions"], list):
            results: list[CategorizedTransaction] = []
            statement_id = data.get("statement_id", "")
            card_last4 = data.get("card_last4", "0000")
            competence_date = data.get("competence_date")
            for item in data["transactions"]:
                if not isinstance(item, dict):
                    raise TypeError("Invalid transaction item in Kafka batch envelope")
                item_tenant = validate_tenant_access(validated_tenant, item.get("tenant_id"))
                merged = {
                    "tenant_id": item_tenant,
                    "statement_id": statement_id,
                    "card_last4": card_last4,
                    "competence_date": competence_date,
                    **item,
                }
                merged["tenant_id"] = item_tenant
                raw_tx = RawTransaction.model_validate(merged)
                results.append(self._pipeline_service.categorize_transaction(raw_tx))
            return results

        normalized = self._normalize_event_dict({**data, "tenant_id": validated_tenant})
        raw_tx = RawTransaction.model_validate(normalized)
        return [self._pipeline_service.categorize_transaction(raw_tx)]

    @staticmethod
    def _normalize_event_dict(data: dict[str, Any]) -> dict[str, Any]:
        """Normalizes BFF Go StatementExtractedKafkaEvent fields to RawTransaction schema."""
        out = dict(data)
        if not out.get("competence_date") and out.get("transaction_date"):
            out["competence_date"] = out["transaction_date"]
        if not out.get("card_last4") and out.get("card_last_four"):
            out["card_last4"] = str(out["card_last_four"])[:4]
        if "installment_current" not in out and "installment_number" in out:
            out["installment_current"] = max(1, int(out["installment_number"] or 1))
        if "installment_total" not in out and "total_installments" in out:
            out["installment_total"] = max(1, int(out["total_installments"] or 1))
        if "amount" in out:
            try:
                from decimal import Decimal

                out["amount"] = Decimal(str(out["amount"])).quantize(Decimal("0.0001"))
            except Exception:
                logger.warning("Could not normalize amount; leaving original value", exc_info=True)
        return out

    def poll_once(self, timeout: float = 1.0) -> list[CategorizedTransaction]:
        """Poll a single message from Kafka, process through the 3-layer pipeline, and commit offset."""
        msg = self._consumer.poll(timeout=timeout)
        if msg is None:
            return []
        if msg.error():
            if msg.error().code() != KafkaError._PARTITION_EOF:
                logger.error("Kafka consumer error: %s", msg.error())
            return []

        try:
            processed = self.handle_payload(msg.value(), msg.headers())
            for item in processed:
                logger.debug(
                    "Kafka event categorized | topic=%s tenant_id=%s category=%s confidence=%s layer=%s",
                    self._topic,
                    getattr(item, "tenant_id", ""),
                    getattr(item, "category_code", ""),
                    getattr(item, "confidence", ""),
                    getattr(item, "classification_layer", ""),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Malformed event routed to DLQ handling / skipped safely: %s", mask_sensitive_pii(str(exc)))
            self._consumer.commit(message=msg, asynchronous=False)
            clear_log_context()
            return []
        self._consumer.commit(message=msg, asynchronous=False)
        clear_log_context()
        return processed

    def subscribe(self) -> None:
        self._consumer.subscribe([self._topic])

    def close(self) -> None:
        self._consumer.close()
