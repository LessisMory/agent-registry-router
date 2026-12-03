# GRC Process Governance Agent

A synthetic governance, risk and compliance assistant that answers cross-system questions over three mock
enterprise systems, deployed as a container on **Amazon ECS Fargate** behind an Application Load Balancer and
invoked by the router through the `http-json` adapter.

| Mock system | Data | Tool |
| :--- | :--- | :--- |
| HOPEX | Business processes | `search_process` |
| Archer | Risks and controls | `get_risks_and_controls` |
| Navex | Policies and procedures | `search_policy_procedure` |

## Layout

```
app.py          FastAPI service: GET /health, POST /invoke {query}
agent.py        Bedrock Converse tool-use loop and system prompt
tools.py        Tool implementations over the mock JSON systems
mock_*.json     Synthetic HOPEX / Archer / Navex data
Dockerfile      Container image for ECS
```

## Run locally

```bash
cd samples/grc_process_agent
pip install -r requirements.txt
uvicorn app:app --port 8080
curl -X POST localhost:8080/invoke -H 'Content-Type: application/json' \
     -d '{"query": "Which controls cover the payment approval process?"}'
```

The model is configurable with `BEDROCK_MODEL_ID`; AWS credentials with Bedrock access are required.
Deployment configuration: [`infra/ecs_fargate/`](../../infra/ecs_fargate/).
