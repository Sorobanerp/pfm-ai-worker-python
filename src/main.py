"""Entrypoint wiring Hexagonal Adapters into the 3-Layer Categorization Worker."""

import importlib
import json
import logging
import os
import signal
import sys
from datetime import UTC, datetime

from src.adapter.out.gemini.gemini_classifier import GeminiStructuredClassifierAdapter
from src.adapter.out.kafka.categorized_producer import KafkaCategorizedEventProducer
from src.adapter.out.postgres.tenant_rule_repository import (
    PostgresTenantRuleRepository,
)
from src.application.pipeline_service import ThreeLayerCategorizationService
from src.config import load_config
from src.health import start_health_server
from src.observability import (
    current_tenant_id,
    current_traceparent,
    init_otel_config,
    is_sensitive_key,
    mask_sensitive_pii,
    mask_value,
)

_kafka_in_mod = importlib.import_module("src.adapter.in.kafka.statement_consumer")
StatementRawExtractedConsumer = _kafka_in_mod.StatementRawExtractedConsumer


_STD_ATTRS = frozenset(
    logging.LogRecord("x", 0, "x", 0, "", (), None).__dict__.keys() | {"message", "asctime", "taskName"}
)


class DatadogStructuredJsonFormatter(logging.Formatter):
    """Datadog Unified JSON log line: service/env/version/tenant_id/trace_id/span_id on every line."""

    def format(self, record: logging.LogRecord) -> str:
        tp = current_traceparent()
        _, trace_id, span_id, _ = tp.split("-")
        log_obj: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": os.getenv("DD_SERVICE", "pfm-ai-worker-python"),
            "env": os.getenv("DD_ENV") or os.getenv("APP_ENV", "local"),
            "version": os.getenv("DD_VERSION", "0.1.0"),
            "tenant_id": current_tenant_id(),
            "trace_id": trace_id,
            "span_id": span_id,
            "dd.trace_id": trace_id,
            "dd.span_id": span_id,
            "traceparent": tp,
            "cloudwatch_logs_enabled": False,
            "logger": record.name,
            "message": mask_sensitive_pii(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key in _STD_ATTRS or key in log_obj or key.startswith("_"):
                continue
            log_obj[key] = "[REDACTED]" if is_sensitive_key(key) else mask_value(value, key)
        if record.exc_info:
            log_obj["error.stack"] = mask_sensitive_pii(self.formatException(record.exc_info))
        return json.dumps(log_obj, default=str)


_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(DatadogStructuredJsonFormatter())
logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "DEBUG").upper(), logging.DEBUG),
    handlers=[_handler],
)
logger = logging.getLogger("pfm-ai-worker")


def main() -> None:
    init_otel_config()
    cfg = load_config()
    bootstrap_servers = cfg.kafka_bootstrap_servers
    group_id = cfg.kafka_group_id
    postgres_dsn = cfg.ai_rules_dsn
    gemini_api_key = cfg.gemini_api_key
    start_health_server(cfg.worker_port)

    rule_repo = PostgresTenantRuleRepository(dsn=postgres_dsn)
    llm_adapter = GeminiStructuredClassifierAdapter(api_key=gemini_api_key)
    producer = KafkaCategorizedEventProducer(bootstrap_servers=bootstrap_servers)

    pipeline_service = ThreeLayerCategorizationService(
        rule_repository=rule_repo,
        llm_classifier=llm_adapter,
        event_publisher=producer,
    )

    consumer = StatementRawExtractedConsumer(
        bootstrap_servers=bootstrap_servers,
        group_id=group_id,
        pipeline_service=pipeline_service,
    )
    consumer.subscribe()

    running = True

    def _shutdown(signum: int, _frame: object) -> None:
        nonlocal running
        logger.info("Received signal %s, shutting down gracefully...", signum)
        running = False

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    logger.info("pfm-ai-worker-python started and listening on statement.raw.extracted")
    try:
        while running:
            consumer.poll_once(timeout=1.0)
    finally:
        consumer.close()
        producer.flush()
        sys.exit(0)


if __name__ == "__main__":
    main()
