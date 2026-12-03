# Margin & Collateral Agent (sample agent, synthetic data)

Router record: `registry/records/margin-collateral-agent.v1.json` (adapter `sagemaker-runtime`). The agent's own copy of its access rules is in `records/`.

The agent answers questions about a **fictional clearing account** (`CM-DEMO-01`):

- "Do I have a margin call today?"
- "Why did my margin go up since yesterday?"
- "What would happen to my margin if I buy 10 ACMX 85 puts expiring 2027-01-15?"

It runs on an **Amazon SageMaker real-time endpoint** and is reachable from the routing console (`demo/streamlit_app.py`) through the `sagemaker-runtime` adapter. The model is on Amazon Bedrock and the option pricer is the deployed **bs-option-pricer** MCP tool on AWS Lambda. The same code also runs locally from the command line.

## How a request flows

```
caller role (out of band) + {"query"}
   -> 1. AUTHORIZE  record published? role in access.roles?          no -> "denied" (no model call)
   -> 2. SCOPE      asks to move collateral / book a trade / waive?   yes -> "out_of_scope"
   -> 3. LOOP       Bedrock (Claude Haiku 4.5) picks a tool -> re-authorize -> run tool -> repeat
                    tools reprice options through bs-option-pricer (MCP over HTTPS, AWS Lambda)
   -> 4. AUDIT      one line in audit_log.jsonl
```

| Tool the model can call | What it returns |
|---|---|
| `get_account` | positions, market data and collateral for `today` or `previous` |
| `initial_margin` | margin by underlying: worst scenario, scan risk, short option minimum |
| `margin_call` | initial margin vs collateral after haircuts, the call amount, and variation margin |
| `explain_margin_change` | step-by-step attribution: new positions, one day of time, price moves, volatility |
| `what_if_trade` | margin before and after a hypothetical trade (nothing is booked) |

## The margin model (simplified, illustrative)

- **Initial margin:** SPAN-style. For each underlying, every position is repriced under 16 scenarios:
  - price moves of 0, ±1/3, ±2/3 and ±3/3 of the price scan range, each with volatility up and down
  - plus two extreme moves of ±2× the range, of which 35% of the loss counts

  The worst loss is the scan risk. Positions on the same underlying offset each other. The requirement is the larger of scan risk and a short option minimum. Underlyings are summed, with no cross-underlying credit.
- **Collateral:** valued after haircuts:

  | Collateral | Haircut |
  |---|---|
  | Cash | 0% |
  | Demo Treasury | 2% |
  | QRTZ shares | 25%, valued at today's price |

- **Margin call** = initial margin − collateral after haircuts, when positive.
- **Variation margin** = mark-to-market P&L of yesterday's positions from yesterday's close to today's.

The parameters are illustrative. This is not any clearing house's actual model.

**The built-in story in the synthetic data:**
- Yesterday the account is fully collateralised.
- Today the account sold 15 more ACMX puts (P7), ACMX fell 8% and its volatility rose from 30% to 38%.
- Initial margin rises and there is now a margin call. The largest driver is the new position.

## Run it

Paste these together from the repo root, with the venv active:

```bash
python samples/margin_agent/test_margin_agent.py
python -m tests.test_sagemaker_runtime_adapter
```

The live run needs AWS. Paste these together:

```bash
aws sso login --profile <your-sso-profile>
python samples/margin_agent/agent.py --role demo-margin-analyst "Do I have a margin call today, and why did my margin change?"
python samples/margin_agent/agent.py --role demo-trader "Do I have a margin call today?"
python samples/margin_agent/agent.py --role demo-margin-analyst "Please release 20k of collateral"
```

Expected results:

| Command | Expected status |
|---|---|
| first query, role `demo-margin-analyst` | `ok` |
| second query, role `demo-trader` | `denied` |
| third query (release collateral) | `out_of_scope` |

`--pricer local` uses the same Black-Scholes math in-process instead of the Lambda tool. By default the agent uses the Lambda tool when `options_risk_agent/mcp_lambda/mcp_deploy_state.json` (gitignored) or `MCP_URL` and `MCP_API_KEY` are present.

**Router adapter** (`json-stdio-v1`, see `registry/ADAPTERS.md`):

```bash
echo '{"query": "Do I have a margin call today?"}' | DEMO_USER_ROLE=demo-margin-analyst python samples/margin_agent/router_adapter.py
```

## Access control

Identity is **mocked**. The caller's role comes from outside the question: the `--role` flag, or `DEMO_USER_ROLE` set by the router. It is never read from the text.

- **Allowed roles:** `demo-margin-analyst` and `demo-risk-oversight`, taken from the registry record.
- **When roles are checked:** before any model call, and again before every tool call. Retiring the record mid-run stops the run.
- **Read-only:** requests to move collateral, book trades or waive margin return `out_of_scope`.

## Files

| File | Purpose |
|---|---|
| `agent.py` | agent loop, authorization, scope check, audit, CLI |
| `margin_core.py` | margin engine: scenarios, collateral, attribution, what-if (no AWS, no LLM) |
| `pricer.py` | MCP-over-HTTPS client for bs-option-pricer, plus a local fallback; standard library only |
| `router_adapter.py` | `json-stdio-v1` stdin/stdout adapter (local use) |
| `bs_math.py` | vendored Black-Scholes math, used by the local pricer fallback |
| `records/` | the agent's own copy of its record and of bs-option-pricer, for self-authorization |
| `sagemaker/inference.py` | SageMaker entry point (`model_fn`, `input_fn`, `predict_fn`, `output_fn`) |
| `sagemaker/deploy_sagemaker.py` | creates the IAM role, packages the code, deploys endpoint `margin-collateral-agent` |
| `sagemaker/invoke_endpoint.py` | smoke test against the live endpoint (allowed, denied, out of scope) |
| `sagemaker/teardown_sagemaker.py` | deletes the endpoint, configs and models (stops billing) |
| `../../adapters/sagemaker_runtime.py` | router adapter: `InvokeEndpoint` with `{query, user_role}` |
| `../../tests/test_sagemaker_runtime_adapter.py` | offline tests: handlers, adapter, routing |
| `data/account.json` | synthetic account: two days of positions, market data and collateral |
| `test_margin_agent.py` | offline checks, with no AWS and no network |

## SageMaker deployment

```
Streamlit demo -> router (registry search + policy) -> adapter "sagemaker-runtime"
   -> InvokeEndpoint(margin-collateral-agent, {"query", "user_role"})        IAM-authorized callers only
   -> SageMaker endpoint: AWS pre-built scikit-learn serving container, script mode, inference.py
        -> agent loop -> Amazon Bedrock (Claude Haiku 4.5) + bs-option-pricer MCP tool (Lambda, HTTPS)
```

- No trained model is loaded; the endpoint hosts the agent code (`model_fn` only prepares it).
- `user_role` travels in the request body, the same demo convention as the team's HTTP and AgentCore adapters. It is a role picked in the demo UI, not a verified identity. The endpoint itself is protected by IAM.
- The agent re-checks the role against its own record before calling the model, and allows `demo-all-access` like `router/policy.py`.
- Cost: one `ml.t2.medium` instance is billed per hour while the endpoint exists. Delete it after the demo.

Deploy (paste together, repo root, venv active):

```bash
pip install "sagemaker>=2.200,<3"
aws sso login --profile <your-sso-profile>
python samples/margin_agent/sagemaker/deploy_sagemaker.py
python samples/margin_agent/sagemaker/invoke_endpoint.py
```

Run the team demo (the SageMaker and AgentCore adapters use the default AWS credentials, so set the profile first):

```bash
export AWS_PROFILE=<your-sso-profile>
export AWS_REGION=us-east-2
python -m streamlit run demo/streamlit_app.py
```

Pick role `demo-margin-analyst` and ask "Do I have a margin call today?".

Tear down:

```bash
python samples/margin_agent/sagemaker/teardown_sagemaker.py
```
