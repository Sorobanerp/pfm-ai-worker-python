"""Resolves Kafka SASL credentials at cold start without ever placing secrets in env/tfvars/state.

Order: explicit env (local/dev tooling) -> AWS Secrets Manager (`KAFKA_CREDENTIAL_ARN`) via boto3, cached.
Secret values are never logged.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class KafkaCredentials:
    bootstrap_servers: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    mechanism: str = "SCRAM-SHA-256"

    def confluent_config(self) -> dict[str, str]:
        return {
            "bootstrap.servers": self.bootstrap_servers,
            "security.protocol": "SASL_SSL",
            "sasl.mechanisms": self.mechanism,
            "sasl.username": self.username,
            "sasl.password": self.password,
        }


_CACHE: dict[str, KafkaCredentials | None] = {}


def parse_credentials_secret(secret_string: str) -> KafkaCredentials | None:
    data = json.loads(secret_string)
    broker = data.get("KAFKA_BROKER") or data.get("bootstrap_servers") or ""
    user = data.get("KAFKA_USERNAME") or data.get("username") or ""
    pwd = data.get("KAFKA_PASSWORD") or data.get("password") or ""
    mech = data.get("KAFKA_SASL_MECHANISM") or data.get("sasl_mechanism") or "SCRAM-SHA-256"
    if not (broker and user and pwd):
        return None
    return KafkaCredentials(broker, user, pwd, mech)


def load_kafka_credentials(secrets_client: object | None = None) -> KafkaCredentials | None:
    """Return cached credentials (cold-start resolution) or None when not configured."""
    if "creds" in _CACHE and secrets_client is None:
        return _CACHE["creds"]
    creds: KafkaCredentials | None = None
    arn = os.getenv("KAFKA_CREDENTIAL_ARN", "").strip()
    env_user = os.getenv("KAFKA_USERNAME", "").strip()
    env_pwd = os.getenv("KAFKA_PASSWORD", "").strip()
    env_broker = os.getenv("KAFKA_BROKER", "").strip()
    if env_user and env_pwd and env_broker:
        creds = KafkaCredentials(
            env_broker, env_user, env_pwd, os.getenv("KAFKA_SASL_MECHANISM", "SCRAM-SHA-256") or "SCRAM-SHA-256"
        )
    elif arn and "*" not in arn:
        client = secrets_client
        if client is None:
            import boto3  # lazy: provided by the Lambda runtime

            client = boto3.client("secretsmanager")
        resp = client.get_secret_value(SecretId=arn)  # type: ignore[attr-defined]
        creds = parse_credentials_secret(resp["SecretString"])
    if secrets_client is None:
        _CACHE["creds"] = creds
    return creds


def load_optional_secret_string(secret_id: str, secrets_client: object | None = None) -> str:
    """Best-effort read of an optional secret (e.g. Gemini API key); empty string when absent/empty."""
    if not secret_id:
        return ""
    try:
        client = secrets_client
        if client is None:
            import boto3

            client = boto3.client("secretsmanager")
        value = client.get_secret_value(SecretId=secret_id).get("SecretString", "")  # type: ignore[attr-defined]
        return str(value).strip()
    except Exception:  # noqa: BLE001 - optional secret: absent/denied => safe fallback
        return ""
