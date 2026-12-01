"""Kafka Producer for topic `tx.categorized` partitioned by `tenant_id` (SASL_SSL, idempotent, flush-before-return)."""

from confluent_kafka import KafkaError, Producer

from src.config import build_confluent_kafka_auth_config
from src.domain.models import CategorizedTransaction
from src.observability import current_traceparent

TX_CATEGORIZED_TOPIC = "tx.categorized"


class KafkaPublishError(RuntimeError):
    """Raised when delivery to `tx.categorized` is not confirmed (the Lambda batch must be retried)."""


class KafkaCategorizedEventProducer:
    """Publishes `CategorizedTransaction` events to `tx.categorized` keyed by `tenant_id`.

    Idempotency: broker-side `enable.idempotence` + `idempotency_key` header/field so the ledger consumer
    deduplicates replays caused by ESM batch retries.
    """

    def __init__(
        self,
        bootstrap_servers: str = "localhost:19092",
        topic: str = TX_CATEGORIZED_TOPIC,
        auth_config: dict[str, str] | None = None,
    ) -> None:
        self._topic = topic
        self._errors: list[str] = []
        conf: dict[str, object] = {
            "bootstrap.servers": bootstrap_servers,
            "acks": "all",
            "enable.idempotence": True,
            "linger.ms": 5,
        }
        conf.update(auth_config if auth_config is not None else build_confluent_kafka_auth_config())
        self._producer = Producer(conf)

    def _on_delivery(self, err: KafkaError | None, _msg: object) -> None:
        if err is not None:
            self._errors.append(str(err.code()) if hasattr(err, "code") else "delivery_error")

    def publish_categorized(self, tx: CategorizedTransaction) -> None:
        payload = tx.model_dump_json().encode("utf-8")
        key = tx.tenant_id.encode("utf-8")
        self._producer.produce(
            topic=self._topic,
            key=key,
            value=payload,
            headers=[
                ("tenant_id", key),
                ("idempotency_key", tx.idempotency_key.encode("utf-8")),
                ("categorization_source", tx.categorization_source.value.encode("utf-8")),
                ("schema_version", b"1.0.0"),
                ("traceparent", current_traceparent().encode("utf-8")),
            ],
            on_delivery=self._on_delivery,
        )
        self._producer.poll(0)

    def flush(self, timeout: float = 10.0) -> None:
        """Block until all messages are delivered; raise `KafkaPublishError` otherwise (never silent loss)."""
        remaining = self._producer.flush(timeout)
        errors, self._errors = self._errors, []
        if remaining or errors:
            raise KafkaPublishError(
                f"tx.categorized delivery not confirmed: undelivered={remaining or 0} errors={errors[:3]}"
            )
