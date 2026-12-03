## Settlement Agent Routing

External routes:

- `GET /settlement/health`
- `POST /settlement/invoke`

ALB routing:

- Path pattern: `/settlement/*`
- Target group: `dtcc-settlement-tg`
- Rewrite: `^/settlement/(.*)$` → `/$1`
- Backend routes remain `/health` and `/invoke`