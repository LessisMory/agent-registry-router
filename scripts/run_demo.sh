#!/usr/bin/env bash
# Load local Aurora settings and launch the explainable routing demo.
set -euo pipefail

repo_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_dir"

if [[ ! -f .env ]]; then
  echo "Missing .env. Create it once with: cp .env.example .env"
  exit 1
fi

# This file is local, Git-ignored configuration owned by the developer.
set -a
source .env
set +a

for name in AWS_PROFILE ROUTER_AURORA_RESOURCE_ARN ROUTER_AURORA_SECRET_ARN; do
  if [[ -z "${!name:-}" || "${!name}" == "<"*">" ]]; then
    echo "Set $name in .env before launching the demo."
    exit 1
  fi
done

if ! aws sts get-caller-identity --profile "$AWS_PROFILE" >/dev/null 2>&1; then
  echo "AWS profile '$AWS_PROFILE' is not authenticated. Run: aws sso login --profile $AWS_PROFILE"
  exit 1
fi

if [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python -m streamlit run demo/streamlit_app.py
fi

exec python3 -m streamlit run demo/streamlit_app.py
