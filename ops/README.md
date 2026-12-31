# Datazo Ops

Aplicação web local e VPS empacotada em **Docker Compose** (**FastAPI + PostgreSQL 16 + backup diário `pg_dump`**) para automatizar o pipeline de enriquecimento, qualificação com IA, validação de e-mails, memória anti-repetição por cliente, sinais de compra concretos, exportação e reposição de hard bounces.

Veja a especificação técnica completa em [SPEC.md](SPEC.md).

## Subir com Docker Compose

```bash
cd /Users/uguazelli/Documents/Projects/Datazo/ops
cp .env.example .env
# Edite POSTGRES_PASSWORD e, em VPS, BASIC_AUTH_USER / BASIC_AUTH_PASSWORD
docker compose up --build -d
```

Acesse **http://127.0.0.1:8084** (healthcheck público em `/healthz`).

Por padrão o app inicia em **`Test mode (free)`**, permitindo testar todas as 6 etapas (incluindo memória entre semanas e sinais de compra concretos com vagas/anúncios simulados) usando o `sample_apollo.csv` sem gastar créditos de API.

## Configurar APIs reais (`ops/.env`)

1. **OpenRouter (Etapa 3 — ICP + `website_hook`):** `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`
2. **Reoon Email Verifier (Etapa 4):** `REOON_API_KEY`, `REOON_MODE=power`
3. **BounceBan (Etapa 4 — opcional, só catch-all):** `BOUNCEBAN_API_KEY`
4. **Anúncios ativos (Etapa 5 — opcionais):**
   - `SEARCHAPI_API_KEY` (Google Ads Transparency Center por domínio exato)
   - `META_AD_LIBRARY_TOKEN` (Meta Ad Library Graph API)
   - Sem essas chaves, o app usa automaticamente toda a camada **gratuita**: vagas reais abertas via APIs públicas de ATS (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Breezy HR, Gupy), crawl de `/careers`, pixels de mídia paga, funding/role-change do Apollo e `website_hook` da IA.
5. **Google Sheets (Etapa 5 — opcional):** salve o JSON da Service Account em `ops/credentials/google-sa.json`.
6. **Segurança em VPS:** defina `BASIC_AUTH_USER` e `BASIC_AUTH_PASSWORD` e mantenha `APP_BIND_HOST=127.0.0.1` atrás de Caddy/Nginx/Cloudflare Tunnel.

Depois de editar `.env`, reinicie:

```bash
docker compose up -d
```

## Memória por Cliente (Retainer Semanal/Mensal)

No botão **Clients & memory** na barra lateral você configura:
- **Company repeat rule:** `Block delivered companies` *(padrão)*, `Cumulative max per company`, ou `Block delivered people only`.
- **Company cooldown (days):** `0` = permanente.
- **Signal language:** `EN` ou `PT-BR` por cliente (afeta sinais e resumos da IA).
- **Priority hiring / signal keywords:** prioriza vagas abertas mais relevantes para cada cliente e cargo do lead.
- **Import suppressions:** cole e-mails/domínios ou envie CSV de entregas anteriores ao Datazo Ops.

Leads e empresas já entregues em semanas anteriores são bloqueados logo na **Etapa 1 (Import)** — evitando gastar créditos nas etapas 2, 3, 4 e 5 — e reforçados por trava dupla na alocação e na reposição de bounces.

## Backups, Restore e Migração SQLite → Postgres

- **Backup automático diário:** o serviço `db-backup` grava `pg_dump -Fc` em `ops/backups/` com retenção de 14 dias.
- **Backup manual:** `./scripts/backup_db.sh`
- **Restore:** `./scripts/restore_db.sh backups/<arquivo>.dump`
- **Migrar SQLite legado (`ops/data/datazo_ops.db`) para Postgres:**
  ```bash
  docker compose run --rm datazo-ops python scripts/migrate_sqlite_to_pg.py --sqlite /app/data/datazo_ops.db
  ```

## Testes automatizados

```bash
docker compose run --rm datazo-ops pytest -v
```
