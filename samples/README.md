# Sample Agents

Four synthetic agents, each on a different AWS runtime, demonstrate that the router reaches any platform through
the same record format and a per-platform adapter. Each has a record in `registry/records/` whose `binding`
selects its adapter.

| Agent | Folder | Runtime | Adapter |
| :--- | :--- | :--- | :--- |
| Counterparty Credit Risk Triage | [`counterparty_credit_risk_agent/`](counterparty_credit_risk_agent/) | Amazon Bedrock AgentCore Runtime | `bedrock-agentcore-runtime` |
| Margin & Collateral | [`margin_agent/`](margin_agent/) | Amazon SageMaker real-time endpoint + MCP pricer on Lambda | `sagemaker-runtime` |
| GRC Process Governance | [`grc_process_agent/`](grc_process_agent/) | Amazon ECS Fargate behind an ALB | `http-json` |
| Settlement Exception Triage | record only (`registry/records/settlement-exception-triage.json`) | HTTPS service with bearer token | `settlement-http-json-v1` |

Shared conventions:

* **Synthetic data only.** No agent reads real accounts, counterparties or systems.
* **Defense in depth.** The router authorizes the caller before invoking; each deployed agent checks the role
  again and refuses out-of-scope roles before calling a model.
* **No side effects.** Agents explain, calculate, retrieve or simulate. Approving, paying, posting or changing
  anything is outside every agent's permissions policy and listed under `human_approval_required`.
