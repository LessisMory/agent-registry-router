# Common Interface

The common interface is what lets agents built by different teams, on different platforms, be discovered,
governed and called the same way. It has two parts: a **record** that describes any agent, and three
**contracts** that isolate where records live, how they are searched and how agents are called.

## 1. The agent record (schema v3)

Schema: [`registry/schema/agent_registry.schema.json`](../registry/schema/agent_registry.schema.json).
Validation: `python scripts/validate_registry.py` (JSON Schema, IAM-style constraint structure, duplicate IDs).

```jsonc
{
  "schema_version": "3.0",
  "identity":  { "id": "margin-collateral-agent", "version": "v1", "kind": "agent",
                 "name": "Margin & Collateral Agent", "owner": "..." },

  "discovery": {
    "description": "Calculates initial margin, margin calls and collateral value after haircuts ...",
    "skills": ["initial margin calculation", "margin call check", "..."],
    "example_queries": ["Do I have a margin call today?", "..."],
    "capabilities": [
      { "statement": "simulates the margin impact of a hypothetical options trade",
        "kind": "action", "actions": ["simulate"], "object": "..." }
    ],
    "scope": { "time": ["current"], "covers": ["..."] },
    "input_requirements": "...", "output_format": "..."
  },

  "lifecycle": { "status": "published", "review_date": "2026-12-03" },
  "access":    { "roles": ["demo-margin-analyst"], "data_class": "synthetic", "risk_tier": "medium" },

  "constraints": {
    "schema": "iam-style-v1",
    "execution_identity": { "type": "aws_iam_role", "mode": "app_only",
                            "credentials": "short-lived, issued by AWS; never stored in the record" },
    "invocation_policy":  { "Statement": [ { "Effect": "Allow",
        "Principal": { "DtccRole": ["demo-margin-analyst"] },
        "Action": "registry:InvokeAgent",
        "Resource": "dtcc:registry:agent/margin-collateral-agent",
        "Condition": { "StringEquals": { "dtcc:DataClass": "synthetic" } } } ] },
    "permissions_policy": { "Statement": [
        { "Effect": "Allow", "Action": ["margin:Calculate", "margin:Explain", "margin:Simulate"], "Resource": ["..."] },
        { "Effect": "Deny",  "Action": ["*:Approve", "*:Execute", "*:Pay", "..."], "Resource": "*" } ] },
    "human_approval_required": ["posting, releasing or substituting collateral ..."]
  },

  "binding": { "adapter": "sagemaker-runtime", "protocol": "sagemaker-runtime",
               "region": "us-east-2", "endpoint_name": "margin-collateral-agent" },
  "export":  { "format_version": "v1", "dependencies": ["boto3"] }
}
```

### Design rules

* **One consumer per block.** Retrieval reads `discovery`; authorization reads `lifecycle`, `access` and
  `constraints`; the adapter factory reads `binding`. A change in one concern cannot silently change another.
* **Policies, not role lists.** `constraints` uses the AWS IAM policy grammar (Effect / Principal / Action /
  Resource / Condition) so that security reviewers can read it without learning a new language, and so that a
  later mapping to real IAM principals does not change the record format.
* **Two policies per agent.** `invocation_policy` says *who may call the agent*. `permissions_policy` says
  *what the agent may do once called*, including explicit denies on side-effect actions.
* **References, never secrets.** Records hold role references and endpoint names. Credentials are issued at call
  time by the platform (SigV4, SageMaker, AgentCore Identity) or read from the environment by the adapter.
* **Controlled vocabulary.** [`action_vocabulary.json`](../registry/schema/action_vocabulary.json) defines 13 read
  actions and 13 side-effect actions. Capability `actions` and policy `Action` verbs are drawn from it, so a
  capability ("calculates margin") and a policy (`Deny *:Pay`) are directly comparable.
* **Retrieval text is minimal.** Embeddings and BM25 index only id, description, skills and example queries.
  Structured capabilities and constraints were measured to add no routing accuracy (see
  [evaluation](../evaluation/README.md)); their value is consistency and auditability.

### Catalog-only agents

`binding.adapter = "catalog-only"` marks an agent that is described and routable but has no deployed runtime.
The router may select it (so users learn which agent owns the task); the execution gate never invokes it.
46 of the 50 records in this repository are catalog-only.

## 2. The three contracts

```python
class BaseRegistry(ABC):                      # registry/base.py
    def list_records(self) -> list[dict]: ...
    def get_record(self, agent_id: str) -> dict | None: ...

class BaseRetriever(ABC):                     # router/retrieval/base.py
    def retrieve(self, query, records=None, authorize=None, *,
                 caller_role=None, method=None, include_trace=False) -> RetrievalResult: ...

class BaseAdapter(ABC):                       # adapters/base.py
    def invoke(self, record: dict, query: str, caller_role: str | None = None) -> Any: ...
```

`RetrievalResult` carries ranked `candidates`, the selection rule (`min_score` or a `passes` predicate), an
optional fail-closed `error` and an optional `trace`. Retrievers that call an external model must only send
candidates the `authorize` callback allowed.

## 3. Platform adapters

| `binding.adapter` | Runtime | Authentication | Notes |
| :--- | :--- | :--- | :--- |
| `bedrock-agentcore-runtime` | Amazon Bedrock AgentCore Runtime | AWS SigV4 with the router's IAM role | Fresh runtime session per call; body `{prompt, user_role}` |
| `sagemaker-runtime` | SageMaker real-time endpoint | AWS SigV4 | JSON body `{query, user_role}` |
| `http-json` | Any HTTPS/HTTP service (ECS Fargate + ALB here) | Network controls | `POST {query, user_role}` |
| `settlement-http-json-v1` | HTTPS service with bearer token | Token from environment | HTTPS only, no redirects, token never echoed in errors |
| `catalog-only` | none | n/a | Never invoked |

## 4. Interoperating with AWS Agent Registry

`scripts/import_aws_registry.py` publishes canonical records into an AWS Agent Registry, embedding the full
schema v3 JSON in each record's custom descriptor. `AwsAgentRegistry` reads them back. A record found in AWS
without that descriptor is converted to an `external-unverified` catalog-only stub with no access grants: it
shows up in search results but authorization always denies it.
