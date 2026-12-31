# Datazo Ops

Aplicação web local empacotada em **Docker Compose** para automatizar o pipeline de 10 etapas de enriquecimento, qualificação com IA, validação de e-mails, exportação e reposição de hard bounces (~500 leads/pedido).

Completamente isolada do site público `datazo.io` (`src/`, `public/`, `wrangler.jsonc`).

## Subir com Docker Compose

```bash
cd ops
cp .env.example .env
docker compose up --build
```

Acesse **http://localhost:8080**.

Por padrão o app inicia em modo **`DRY-RUN (Simulado)`**, permitindo testar todas as 10 etapas usando o CSV de exemplo embutido (`sample_apollo.csv`) sem gastar créditos de API.

## Configurar APIs reais (`ops/.env`)

1. **OpenRouter (Etapa 3 — Classificação de ICP):**
   - `OPENROUTER_API_KEY=...`
   - `OPENROUTER_MODEL=google/gemini-2.5-flash` (ou qualquer modelo suportado pelo OpenRouter)
2. **Reoon Email Verifier (Etapa 6):**
   - `REOON_API_KEY=...` (https://emailverifier.reoon.com/api-settings/)
   - `REOON_MODE=power` (`power` recomendado; `quick` não detecta catch-all)
3. **BounceBan (Etapa 7 — opcional, apenas catch-all):**
   - `BOUNCEBAN_API_KEY=...`
4. **Google Sheets (Etapa 9):**
   - Salve o JSON da Service Account em `ops/credentials/google-sa.json`.
   - Compartilhe a planilha do cliente como **Editor** com o `client_email` exibido no modal **Configurações & APIs** da interface.

Depois de editar `.env`, reinicie o container:

```bash
docker compose restart
```

Alternativamente, você pode alternar `DRY-RUN` ↔ `LIVE` direto pelo botão no topo da barra lateral.

## Testes automatizados

```bash
docker compose run --rm datazo-ops pytest -v
```

Ou localmente com Python:

```bash
cd ops
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

## Persistência & Cache

Todos os dados ficam em `ops/data/datazo_ops.db` (SQLite em modo WAL):
- Pedidos, empresas, leads, histórico de jobs e reposições.
- **Cache global (30 dias)** de domínios verificados e e-mails validados para evitar pagar duas vezes em clientes diferentes.
- **Blacklist global permanente** de `hard_bounced`.
