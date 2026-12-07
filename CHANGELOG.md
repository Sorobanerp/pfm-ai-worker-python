# Changelog — `pfm-ai-worker-python`

Todas as alterações notáveis neste repositório são documentadas neste arquivo seguindo o padrão [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e versionamento semântico [SemVer 2.0.0](https://semver.org/lang/pt-BR/).

---

## [Unreleased]

---

## [2.1.0] - 2026-12-07

### Security
- **Fail-Closed Default Environment (`src/config.py`, `src/main.py`):** Removido fallback inseguro `APP_ENV=local` no formatador de logs estruturados (padrão `prod`) e padronizada detecção explícita de ambiente local exclusivamente para `APP_ENV in ("local", "development")`.

---

## [2.0.1] - 2026-12-06

### Security
- **Zero-Trust Envelope & Tenant Validation:** Validação estrita de envelope JSON e `tenant_id` (UUID RFC 4122) em `src/adapter/in/lambda_handler.py` e `src/adapter/in/kafka/statement_consumer.py`, rejeitando payloads inválidos, UUIDs ausentes/malformados e acessos cross-tenant entre envelope/header e itens do lote.
- **Bandit B101 Hardening:** Substituição de `assert` em código de produção (`src/adapter/in/lambda_handler.py`) por `RuntimeError` explícito.
- **LGPD Log Sanitization:** Ampliação de `mask_sensitive_pii` em `src/observability.py` para cobrir e-mails, CNPJs e tokens `Bearer`, além de sanitização de mensagens de exceção no consumidor Kafka.
- **Supply Chain CI:** Pinagem do reusable workflow em `.github/workflows/ci.yml` para SHA de commit imutável de 40 caracteres.

### Changed
- Cobertura de testes unitários elevada acima de **90%** (excluindo `src/contracts/*`), cobrindo `lambda_handler`, `credentials`, `config`, `statement_consumer` e `observability`.

---

## [2.0.0] - 2026-12-06

### Breaking Changes
- **Domínio Single-Owner (PF / PJ):** Sincronizados os stubs Protobuf/gRPC Python de `pfm-contracts` (`src/contracts/pfm/v1/`), removendo tipos e RPCs de família/membros/convites (`FamilyRole`, `FamilyMember`, `InviteFamilyMember`, `ListFamilyMembers`, `RemoveFamilyMember`) e adotando `AccountHolderType` (`PF` | `PJ`) e `SUBSCRIPTION_PLAN_BUSINESS_PJ`.

### Added
- Entrypoint Serverless **AWS Lambda Arm64** (`src/adapter/in/lambda_handler.py`) conforme **ADR-009**: custo \$0 ocioso, sem conexão direta ao PostgreSQL (`InMemoryZeroDbRuleRepository`), compatível com eventos Kafka/Upstash, SQS e invocação direta, devolvendo eventos para `tx.categorized`.
- Entrypoint contínuo **Kubernetes/KEDA** (`src/adapter/in/kafka_worker.py`) com `KafkaWorkerRunner` e *graceful shutdown* (`SIGTERM`/`SIGINT`).
- Padronização de governança DevEx (`README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`) e workflow de validação de **Conventional Commits** em Pull Requests para `develop` e `main`.

---

## [0.2.0] - 2026-11-20

### Added
- Arquitetura Hexagonal estrita sem driver PostgreSQL; funil L1/L2 ONNX/L3 LLM com Circuit Breaker e DLQ cifrada.

### Changed
- Alinhamento com a arquitetura **PFM Core Banking V3.0 (Production-Ready FinOps & Multi-Cloud)**.

### Security
- Aplicação estrita de políticas Zero-Trust (OIDC sem chaves estáticas, Trivy/Semgrep/Gitleaks gates e isolamento por tenant).

### Infrastructure
- Instrumentação OpenTelemetry Python e cobertura $\ge 95\%$ no SonarCloud Portfolio.

---

## [0.1.0] - 2026-11-15

### Added
- Estrutura inicial do repositório `pfm-ai-worker-python`, pipelines GitHub Actions e integração ao ecossistema Gitflow `Sorobanerp`.
