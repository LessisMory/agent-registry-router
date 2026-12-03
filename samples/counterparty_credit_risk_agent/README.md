# Counterparty Credit Risk Triage Agent

A synthetic triage assistant for counterparty credit risk, deployed to **Amazon Bedrock AgentCore Runtime**
and invoked by the router through the `bedrock-agentcore-runtime` adapter (AWS SigV4).

## Behavior

* Helps an authorized risk analyst investigate synthetic credit deterioration, uncollateralized exposure,
  margin shortfall, collateral concentration and wrong-way risk.
* Uses one tool, `lookup_counterparty_credit_risk_guidance`, which returns deterministic checks and escalation
  steps for a scenario.
* Does not make credit decisions, predict default or give investment advice.
* Accepts only `demo-risk-analyst`; any other role is denied **before** the model is invoked. Every request is
  written to an audit log.

## Layout

```
app/CounterpartyCreditRiskAssistant/
  main.py                          AgentCore entrypoint: input validation, role check, Strands agent, audit log
  counterparty_credit_guidance.py  Deterministic guidance used by the tool
  model/                           Bedrock model loader
  mcp_client/, skills/             Optional tool and skill loading
  tests/                           Offline tests for the guidance logic
agentcore/
  agentcore.json, aws-targets.json Runtime and deployment-target configuration (account ID is a placeholder)
  cdk/                             AWS CDK stack used by `agentcore deploy`
```

## Run

```bash
cd samples/counterparty_credit_risk_agent
python app/CounterpartyCreditRiskAssistant/tests/test_counterparty_credit_guidance.py   # offline
agentcore dev                                                                           # local server
agentcore deploy                                                                        # your AWS account
```

Router-side IAM policy and invocation details: [`infra/agentcore/`](../../infra/agentcore/).

`user_role` / `X-Demo-Role` is a demo stand-in for identity. In production the role must come from a trusted
identity provider; see [`infra/iam_callers/`](../../infra/iam_callers/) for binding invocation to real IAM roles.
