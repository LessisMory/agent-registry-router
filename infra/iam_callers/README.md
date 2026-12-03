# Real AWS IAM for agent invocation

The registry's `constraints.invocation_policy` is evaluated by the router in Python. This component shows how the
same decision maps onto real AWS IAM for agents that run on AWS, so that "who may call this agent" is enforced by
AWS and not only by the router. It covers the AgentCore runtimes; catalog-only records have no runtime to protect.

## Problem it addresses
The Risk runtime takes the caller's role from the `X-Demo-Role` header / `user_role` field, which the caller sets
itself. Anyone allowed to invoke the runtime can claim any role. Real IAM moves the "who may call this agent"
decision to AWS.

## What was created (us-east-2)
Only two new roles; no existing runtime, execution role or resource policy was modified.

| Role | Inline policy | Allows |
|---|---|---|
| `capstone-caller-risk-analyst` | `invoke-risk-runtime` | `bedrock-agentcore:InvokeAgentRuntime` on the Risk runtime and its DEFAULT endpoint only |
| `capstone-caller-ops-analyst` | `invoke-settlement-runtime` | the same action on the Settlement runtime and its DEFAULT endpoint only |

- Trust (`trust-caller-v2.json`): account root principal + `ArnLike aws:PrincipalArn` on the
  team SSO permission set, so any team member's SSO session can assume the roles.
- Tags `Project=capstone`, `Owner=agent-router`; max session 1 h. No account IDs or ARNs are stored in the files
  (`${ACCT}` placeholder, filled at run time).

Mapping to the record's `constraints` block:

| `constraints` field | Real AWS counterpart |
|---|---|
| `invocation_policy` | caller role's identity policy (who may invoke which runtime) |
| `permissions_policy` | the agent's execution role (what the agent may call downstream) |
| `execution_identity` | the execution role itself |

## Evidence
1. **Policy simulator** (`iam simulate-custom-policy`, nothing created): 8/8 cases as expected
   (2 callers × 2 runtimes × runtime/endpoint ARN). Access Analyzer `validate-policy`: 0 findings on all 4 files.
2. **Live invocation** (`invoke_test.py`, one call per case):

| Case | Assumed role → runtime | Result |
|---|---|---|
| a | risk-analyst → Risk | HTTP 200, full answer (IAM allowed, app answered) |
| b | ops-analyst → Risk | HTTP 403 `AccessDeniedException` (IAM rejected) |
| c | ops-analyst → Settlement | HTTP 200, app returned `decision: deny` (IAM allowed; app requires `demo-settlement-analyst`) |
| d | risk-analyst → Settlement | HTTP 403 `AccessDeniedException` (IAM rejected) |

Denials read "no identity-based policy allows the bedrock-agentcore:InvokeAgentRuntime action" (implicit deny).

## Two layers of authorization
- **AWS layer (IAM):** can this caller reach this runtime at all? Enforced by AWS.
- **App layer (`user_role`):** checked inside the agent. Still self-declared by the caller.

## Limits (not yet solved)
- `user_role` is not bound to the IAM role: a risk-analyst caller can still send any `user_role` to the Risk runtime.
- The roles restrict a caller only when it uses them. The SSO admin role and other broad principals can still invoke
  both runtimes, because neither runtime has a resource-based policy.
- Covers AgentCore only. Margin (SageMaker) can be gated by `sagemaker:InvokeEndpoint` in the same way; GRC (on ECS Fargate) and
  the EC2 settlement-triage agent sit behind an ALB with bearer/no auth and would need an IAM-authenticated gateway first.
- Case c has not shown a full Settlement answer yet (needs `user_role=demo-settlement-analyst`).

## Next steps
1. Router: map `caller_role` → caller IAM role, assume it before invoking, and derive `user_role` from that mapping
   instead of accepting it from the request. Show "assumed <role> → AWS: allowed / AccessDenied" in the demo trace.
2. Runtime resource policies allowing only the `capstone-caller-*` roles (closes the admin bypass; would also block
   current direct callers, so coordinate first).
3. Harden existing execution roles: `aws:SourceAccount` / `aws:SourceArn` on trust policies; replace
   `AmazonSageMakerFullAccess` on the Margin role with a minimal policy.

## Files (`infra/iam_callers/`)
`caller-risk-analyst.json`, `caller-ops-analyst.json`, `trust-caller.json`, `trust-caller-v2.json`,
`real_iam_sim.py` (simulation), `invoke_test.py` (live test; each run sends 4 invokes),
`create_roles.ps1` / `cleanup_roles.ps1` (dry run by default; `-Execute` to act; cleanup only deletes roles tagged
`Project=capstone`, `Owner=agent-router`).
