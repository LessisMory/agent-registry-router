# Infrastructure

Deployment and identity configuration for the agents the router invokes. Account IDs, role hashes and endpoint
hostnames are placeholders (`123456789012`, `EXAMPLE…`, `example.com`); scripts read the real account ID from
STS at run time and never write it to disk.

| Folder | Purpose |
| :--- | :--- |
| [`agentcore/`](agentcore/) | IAM policy granting the router `InvokeAgentRuntime` on the AgentCore sample, plus deploy and verify commands |
| [`ecs_fargate/`](ecs_fargate/) | ECS task definition, task trust policy (scoped with `aws:SourceAccount` / `aws:SourceArn`), Bedrock policy and ALB path routing for HTTP agents |
| [`iam_callers/`](iam_callers/) | Real IAM caller roles that enforce "who may invoke which runtime" in AWS, with policy-simulator and live-invocation evidence |

The record's `constraints` block maps onto these resources as follows:

| `constraints` field | AWS counterpart |
| :--- | :--- |
| `invocation_policy` | Caller role identity policy (and, next, runtime resource policies) |
| `permissions_policy` | The agent's execution role |
| `execution_identity` | The execution role itself |
