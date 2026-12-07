"""OpenTelemetry OTLP configuration, W3C traceparent propagation, and LGPD PII sanitizer."""

from __future__ import annotations

import contextvars
import ipaddress
import json
import os
import re
import secrets
import urllib.parse
from dataclasses import dataclass

DEFAULT_OTLP_ENDPOINT = "https://otel-collector.pfm.internal:4318"
DEFAULT_SERVICE_NAME = "pfm-ai-worker-python"

_CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-\d{2}\b|\b\d{11}\b")
_CNPJ_RE = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")
_CPF_KV_RE = re.compile(r'(?i)("?cpf"?\s*[:=]\s*"?)([^"\s,}]+)("?)')
_PAN_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_CARD_KV_RE = re.compile(r'(?i)("?(?:card_?number|pan)"?\s*[:=]\s*"?)([^"\s,}]+)("?)')
_PASS_RE = re.compile(
    r'(?i)("?(?:pdf_?password|password|token|access_?token|refresh_?token|secret|api_?key|authorization)"?\s*[:=]\s*"?)([^"\s,}]+)("?)'
)
_NFCE_KEY_44_RE = re.compile(r"^\d{44}$")
_W3C_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
_TENANT_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ALLOWED_SEFAZ_SUFFIXES = (".gov.br", ".sefaz.gov.br", ".fazenda.gov.br")
_BLOCKED_SSRF_HOSTS = ("169.254.169.254", "127.0.0.1", "localhost", "0.0.0.0", "[::1]", "metadata.google.internal")


def is_valid_tenant_uuid(tenant_id: str | None) -> bool:
    """Return True when tenant_id is a valid RFC 4122 UUID string."""
    return bool(tenant_id and _TENANT_UUID_RE.match(str(tenant_id).strip()))


def validate_tenant_uuid(tenant_id: str | None) -> str:
    """Strictly validate that tenant_id is a non-empty RFC 4122 UUID."""
    cleaned = str(tenant_id or "").strip()
    if not _TENANT_UUID_RE.match(cleaned):
        raise ValueError("Invalid or missing tenant_id: must be a valid UUID")
    return cleaned


def validate_tenant_access(authenticated_tenant_id: str | None, payload_tenant_id: str | None) -> str:
    """Enforce Zero-Trust tenant isolation between envelope/header tenant and payload tenant."""
    auth_tenant = validate_tenant_uuid(authenticated_tenant_id)
    req_tenant = str(payload_tenant_id or "").strip()
    if req_tenant:
        req_tenant = validate_tenant_uuid(req_tenant)
        if auth_tenant.lower() != req_tenant.lower():
            raise ValueError("Cross-tenant access rejected: payload tenant_id does not match envelope tenant_id")
    return auth_tenant


def validate_pdf_magic_bytes_in_ram(payload: bytes | bytearray | memoryview) -> bool:
    """Strictly validate %PDF- magic bytes in RAM buffer before parsing (OWASP A04/A05)."""
    if not payload or len(payload) < 5:
        raise ValueError("Invalid PDF payload in RAM: missing %PDF- magic bytes header")
    header = bytes(payload[:5])
    if header != b"%PDF-":
        raise ValueError("Invalid PDF payload in RAM: must start with %PDF- magic bytes")
    return True


def validate_nfce_access_key(access_key: str) -> str:
    """Strictly validate 44-digit numeric SEFAZ NFC-e access key (OWASP A03/A04)."""
    cleaned = (access_key or "").strip()
    if not _NFCE_KEY_44_RE.match(cleaned):
        raise ValueError("Invalid NFC-e access key: must contain strictly 44 numeric digits")
    return cleaned


def validate_external_url_no_ssrf(url: str) -> str:
    """Allow only https URLs on *.gov.br hostnames; block IP literals, userinfo, odd ports, metadata (OWASP A10)."""
    cleaned = (url or "").strip()
    try:
        parsed = urllib.parse.urlparse(cleaned)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("SSRF blocked: malformed URL") from exc
    if parsed.scheme != "https":
        raise ValueError("SSRF blocked: only HTTPS scheme is permitted for external SEFAZ/fiscal URLs")
    if parsed.username is not None or parsed.password is not None or "@" in (parsed.netloc or ""):
        raise ValueError("SSRF blocked: userinfo in URL is forbidden")
    if port not in (None, 443):
        raise ValueError("SSRF blocked: non-standard port is forbidden")
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    if not host or is_ip or host in _BLOCKED_SSRF_HOSTS or host.startswith(("10.", "192.168.", "172.16.", "169.254.")):
        raise ValueError(f"SSRF blocked: internal, IP-literal or metadata host '{host}' is forbidden")
    if not host.endswith(_ALLOWED_SEFAZ_SUFFIXES):
        raise ValueError(f"SSRF blocked: untrusted external domain '{host}' (only *.gov.br allowed)")
    return cleaned


_NFCE_KEY_IN_TEXT_RE = re.compile(r"(?<!\d)(\d{44})(?!\d)")


def extract_nfce_access_key(source: str) -> str:
    """Extract the 44-digit NFC-e access key from a SEFAZ QR-code URL (param `p`/`chNFe`) or raw/spaced text.

    URLs are SSRF-validated (https + *.gov.br) before parsing.
    """
    text = (source or "").strip()
    if text.lower().startswith(("http://", "https://")):
        validate_external_url_no_ssrf(text)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(text).query)
        for name in ("chNFe", "p"):
            for val in query.get(name, []):
                m = _NFCE_KEY_IN_TEXT_RE.search(val.split("|")[0])
                if m:
                    return validate_nfce_access_key(m.group(1))
        raise ValueError("Invalid NFC-e URL: access key not found")
    digits_only = re.sub(r"[\s.]", "", text)
    return validate_nfce_access_key(digits_only)


@dataclass(frozen=True)
class OtlpRuntimeConfig:
    service_name: str
    endpoint: str
    noop: bool
    logs_injection: bool


def init_otel_config() -> OtlpRuntimeConfig:
    svc = os.getenv("OTEL_SERVICE_NAME", DEFAULT_SERVICE_NAME).strip() or DEFAULT_SERVICE_NAME
    ep = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    noop = not ep or ep.lower() == "noop"
    resolved_ep = DEFAULT_OTLP_ENDPOINT if noop else ep
    logs_inj = os.getenv("DD_LOGS_INJECTION", "true").strip().lower() != "false"
    return OtlpRuntimeConfig(
        service_name=svc,
        endpoint=resolved_ep,
        noop=noop,
        logs_injection=logs_inj,
    )


def ensure_traceparent(incoming: str | None = None) -> str:
    if incoming and _W3C_RE.match(incoming.strip()):
        return incoming.strip()
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


_tenant_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("tenant_id", default="")
_traceparent_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("traceparent", default="")
_SENSITIVE_KEYS = (
    "cpf", "password", "pdf_password", "token", "authorization",
    "card_number", "secret", "api_key", "apikey", "pan",
)


def set_log_context(tenant_id: str | None, traceparent: str | None) -> str:
    """Bind tenant_id + W3C traceparent (generated when absent/invalid) to the current context."""
    tp = ensure_traceparent(traceparent)
    _tenant_ctx.set(tenant_id or "")
    _traceparent_ctx.set(tp)
    return tp


def clear_log_context() -> None:
    _tenant_ctx.set("")
    _traceparent_ctx.set("")


def current_tenant_id() -> str:
    return _tenant_ctx.get()


def current_traceparent() -> str:
    """Current traceparent; generates and binds one if none is set."""
    tp = _traceparent_ctx.get()
    if not tp:
        tp = ensure_traceparent(None)
        _traceparent_ctx.set(tp)
    return tp


def traceparent_from_trace_id(trace_id: str | None) -> str | None:
    """Build a traceparent from a bare 32-hex metadata.trace_id (new span id)."""
    if trace_id and re.fullmatch(r"[0-9a-f]{32}", trace_id.strip().lower()):
        return f"00-{trace_id.strip().lower()}-{secrets.token_hex(8)}-01"
    return None


def is_sensitive_key(key: str) -> bool:
    k = key.lower()
    return any(s in k for s in _SENSITIVE_KEYS)


def mask_value(value: object, key: str = "") -> object:
    """Recursively mask PII in structured (extra) values."""
    if key and is_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): mask_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [mask_value(v) for v in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return mask_sensitive_pii(str(value))


def mask_sensitive_pii(raw: str) -> str:
    if not raw:
        return ""
    masked = _BEARER_RE.sub("Bearer [REDACTED]", raw)
    masked = _PASS_RE.sub(r"\1[REDACTED]\3", masked)
    masked = _CARD_KV_RE.sub(r"\1[PAN_MASKED]\3", masked)
    masked = _CPF_KV_RE.sub(r"\1[CPF_MASKED]\3", masked)
    masked = _EMAIL_RE.sub("[EMAIL_MASKED]", masked)
    masked = _CNPJ_RE.sub("[CNPJ_MASKED]", masked)
    masked = _PAN_RE.sub("[PAN_MASKED]", masked)
    masked = _CPF_RE.sub("[CPF_MASKED]", masked)
    return masked


def format_structured_json_log(
    level: str, message: str, traceparent: str | None = None
) -> str:
    tp = ensure_traceparent(traceparent)
    parts = tp.split("-")
    lvl = (level or "INFO").strip().upper() or "INFO"
    payload = {
        "level": lvl,
        "dd.service": DEFAULT_SERVICE_NAME,
        "dd.env": "production",
        "dd.version": "0.1.0",
        "dd.trace_id": parts[1],
        "dd.span_id": parts[2],
        "traceparent": tp,
        "message": mask_sensitive_pii(message),
    }
    return json.dumps(payload)
