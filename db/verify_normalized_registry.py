"""Check normalized Aurora relations against the canonical v3 catalog."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import boto3

from import_catalog import DEFAULT_CATALOG, load_catalog


ACTUAL_COUNTS_SQL = """
SELECT 'skills' AS category, agent_id, count(*)::bigint AS total FROM agent_registry.agent_skill_links GROUP BY agent_id
UNION ALL SELECT 'examples', agent_id, count(*)::bigint FROM agent_registry.agent_example_queries GROUP BY agent_id
UNION ALL SELECT 'roles', agent_id, count(*)::bigint FROM agent_registry.agent_role_assignments GROUP BY agent_id
UNION ALL SELECT 'capability_actions', agent_id, count(*)::bigint FROM agent_registry.agent_capability_actions GROUP BY agent_id
UNION ALL SELECT 'statements', agent_id, count(*)::bigint FROM agent_registry.agent_policy_statements GROUP BY agent_id
UNION ALL SELECT 'policy_roles', p.agent_id, count(*)::bigint FROM agent_registry.policy_statement_roles x JOIN agent_registry.agent_policy_statements p USING (policy_statement_id) GROUP BY p.agent_id
UNION ALL SELECT 'policy_actions', p.agent_id, count(*)::bigint FROM agent_registry.policy_statement_actions x JOIN agent_registry.agent_policy_statements p USING (policy_statement_id) GROUP BY p.agent_id
UNION ALL SELECT 'policy_resources', p.agent_id, count(*)::bigint FROM agent_registry.policy_statement_resources x JOIN agent_registry.agent_policy_statements p USING (policy_statement_id) GROUP BY p.agent_id
UNION ALL SELECT 'policy_conditions', p.agent_id, count(*)::bigint FROM agent_registry.policy_conditions x JOIN agent_registry.agent_policy_statements p USING (policy_statement_id) GROUP BY p.agent_id
"""


def field_value(field):
    return next(iter(field.values())) if field else None


def as_list(value):
    return value if isinstance(value, list) else [value]


def condition_count(statement):
    return sum(len(as_list(value)) for values in statement.get('Condition', {}).values()
               for value in values.values())


def expected_counts(records):
    expected = defaultdict(lambda: defaultdict(int))
    for record in records:
        agent_id, discovery = record['identity']['id'], record['discovery']
        expected['skills'][agent_id] = len(discovery['skills'])
        expected['examples'][agent_id] = len(discovery.get('example_queries', []))
        expected['roles'][agent_id] = len(record.get('access', {}).get('roles', []))
        expected['capability_actions'][agent_id] = sum(len(c['actions']) for c in discovery['capabilities'])
        for policy_name in ('invocation_policy', 'permissions_policy'):
            for statement in record['constraints'][policy_name]['Statement']:
                expected['statements'][agent_id] += 1
                expected['policy_actions'][agent_id] += len(as_list(statement['Action']))
                expected['policy_resources'][agent_id] += len(as_list(statement.get('Resource', '*')))
                expected['policy_conditions'][agent_id] += condition_count(statement)
                if policy_name == 'invocation_policy':
                    expected['policy_roles'][agent_id] += len(statement.get('Principal', {}).get('DtccRole', []))
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resource-arn', required=True)
    parser.add_argument('--secret-arn', required=True)
    parser.add_argument('--database', default='postgres')
    parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--profile', default=None)
    parser.add_argument('--region', default='us-east-2')
    args = parser.parse_args()
    records = load_catalog(args.catalog)
    agent_ids, expected = {r['identity']['id'] for r in records}, expected_counts(records)
    client = boto3.Session(profile_name=args.profile, region_name=args.region).client('rds-data')
    response = client.execute_statement(resourceArn=args.resource_arn, secretArn=args.secret_arn,
                                        database=args.database, sql=ACTUAL_COUNTS_SQL)
    actual = defaultdict(lambda: defaultdict(int))
    for row in response.get('records', []):
        actual[field_value(row[0])][field_value(row[1])] = field_value(row[2])
    response = client.execute_statement(resourceArn=args.resource_arn, secretArn=args.secret_arn,
                                        database=args.database,
                                        sql="SELECT agent_id FROM agent_registry.agents WHERE schema_version = '3.0'")
    actual_agent_ids = {field_value(row[0]) for row in response.get('records', [])}
    mismatches = {category: sum(actual[category][agent_id] != expected[category][agent_id]
                                for agent_id in agent_ids) for category in sorted(expected)}
    report = {'expected_v3_agents': len(agent_ids), 'actual_v3_agents': len(actual_agent_ids),
              'missing_agents': sorted(agent_ids - actual_agent_ids),
              'unexpected_agents': sorted(actual_agent_ids - agent_ids),
              'parity_mismatches': mismatches,
              'passed': actual_agent_ids == agent_ids and not any(mismatches.values())}
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report['passed']:
        raise SystemExit('Normalized-table parity verification failed.')


if __name__ == '__main__':
    main()
