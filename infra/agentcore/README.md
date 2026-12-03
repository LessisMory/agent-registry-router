# Counterparty Credit Risk AgentCore deployment

The Counterparty Credit Risk Agent is deployed to Amazon Bedrock AgentCore Runtime, not ECS/Fargate or an ALB.

## Source and target

- Source project: `samples/counterparty_credit_risk_agent/`
- Runtime: `CounterpartyCreditRiskAssistant`
- Target: `dev-us-east-2`
- Region: `us-east-2`

## Deploy and verify

```bash
aws sso login --profile <your-sso-profile>
export AWS_PROFILE=<your-sso-profile>
export AWS_REGION=us-east-2

cd samples/counterparty_credit_risk_agent
agentcore validate
agentcore deploy
agentcore status --target dev-us-east-2 --runtime CounterpartyCreditRiskAssistant --json
```

## Demo invocation

```bash
agentcore invoke --target dev-us-east-2 --runtime CounterpartyCreditRiskAssistant -H "X-Demo-Role: demo-risk-analyst" --stream "How should I triage a margin shortfall?"
```

`X-Demo-Role` is mock authorization for the synthetic demo only. A production router must derive roles from a trusted identity provider.

## Smart Router integration

Attach `router-invoke-policy.json` to the Smart Router's IAM role. The router uses the central record in `registry/records/` and the adapter `bedrock-agentcore-runtime` to invoke this runtime with AWS SigV4.
