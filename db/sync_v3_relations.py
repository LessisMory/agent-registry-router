"""Materialize v3 JSON registry records into Aurora relational tables.

Run apply_migrations.py and import_catalog.py first. This adapter deliberately
keeps the source JSON snapshots intact; it only rebuilds relational projections
for each supplied v3 agent record.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import boto3

from import_catalog import DEFAULT_CATALOG, load_catalog, text_parameter


def execute(client, args, sql, parameters=None):
    return client.execute_statement(resourceArn=args.resource_arn, secretArn=args.secret_arn,
                                    database=args.database, sql=sql, parameters=parameters or [])


def string_list(value):
    return value if isinstance(value, list) else [value]


def integer_parameter(name, value):
    return {"name": name, "value": {"longValue": int(value)}}


def upsert_lookup_id(client, args, table, value_column, id_column, value):
    """Return the stable surrogate key for a normalized lookup value.

    The identifiers are constants selected by this adapter, not user input.
    This keeps the Data API parameterized while allowing the same skill, role,
    action, or resource to be shared by many agent records.
    """
    response = execute(client, args, f'''INSERT INTO agent_registry.{table} ({value_column})
        VALUES (:value)
        ON CONFLICT ({value_column}) DO UPDATE SET {value_column} = EXCLUDED.{value_column}
        RETURNING {id_column}''', [text_parameter('value', value)])
    return response['records'][0][0]['longValue']


def condition_values(value):
    """Normalize IAM condition scalars and arrays into relational rows."""
    return value if isinstance(value, list) else [value]


def synchronize_record(client, args, record):
    agent_id = record['identity']['id']
    # Child projections are rebuilt together. The source record/version remains
    # available even if a future schema needs a new projection. All runtime
    # collections are written to normalized tables; catalog files are canonical.
    for table in ('agent_skill_links', 'agent_example_queries', 'agent_role_assignments'):
        execute(client, args, f'DELETE FROM agent_registry.{table} WHERE agent_id = :agent_id',
                [text_parameter('agent_id', agent_id)])
    for table in ('agent_capabilities', 'agent_scopes',
                  'agent_execution_identities', 'agent_policy_statements'):
        execute(client, args, f'DELETE FROM agent_registry.{table} WHERE agent_id = :agent_id',
                [text_parameter('agent_id', agent_id)])
    execute(client, args, 'UPDATE agent_registry.agents SET schema_version = :schema_version WHERE agent_id = :agent_id',
            [text_parameter('schema_version', record['schema_version']), text_parameter('agent_id', agent_id)])

    for position, skill in enumerate(record['discovery']['skills'], 1):
        skill_id = upsert_lookup_id(client, args, 'skills', 'skill_name', 'skill_id', skill)
        execute(client, args, '''INSERT INTO agent_registry.agent_skill_links
            (agent_id, skill_id, position) VALUES (:agent_id, :skill_id, :position)''',
                [text_parameter('agent_id', agent_id), integer_parameter('skill_id', skill_id),
                 integer_parameter('position', position)])
    for position, query in enumerate(record['discovery'].get('example_queries', []), 1):
        execute(client, args, '''INSERT INTO agent_registry.agent_example_queries
            (agent_id, position, query_text) VALUES (:agent_id, :position, :query_text)''',
                [text_parameter('agent_id', agent_id), integer_parameter('position', position),
                 text_parameter('query_text', query)])
    for role in record.get('access', {}).get('roles', []):
        role_id = upsert_lookup_id(client, args, 'roles', 'role_name', 'role_id', role)
        execute(client, args, '''INSERT INTO agent_registry.agent_role_assignments
            (agent_id, role_id) VALUES (:agent_id, :role_id)''',
                [text_parameter('agent_id', agent_id), integer_parameter('role_id', role_id)])
    for capability in record['discovery']['capabilities']:
        execute(client, args, '''INSERT INTO agent_registry.agent_capabilities
            (agent_id, capability_id, statement, kind, object_text, conflict)
            VALUES (:agent_id, :capability_id, :statement, :kind, :object_text, NULLIF(:conflict, ''))''',
            [text_parameter('agent_id', agent_id), text_parameter('capability_id', capability['id']),
             text_parameter('statement', capability['statement']), text_parameter('kind', capability['kind']),
             text_parameter('object_text', capability['object']),
             text_parameter('conflict', capability['conflict'] or '')])
        for action in capability['actions']:
            action_id = upsert_lookup_id(client, args, 'actions', 'action_name', 'action_id', action)
            execute(client, args, '''INSERT INTO agent_registry.agent_capability_actions
                (agent_id, capability_id, action_id) VALUES (:agent_id, :capability_id, :action_id)''',
                    [text_parameter('agent_id', agent_id), text_parameter('capability_id', capability['id']),
                     integer_parameter('action_id', action_id)])
    for scope_type, values in record['discovery']['scope'].items():
        for position, value in enumerate(values, 1):
            execute(client, args, 'INSERT INTO agent_registry.agent_scopes (agent_id, scope_type, position, value) VALUES (:agent_id, :scope_type, :position, :value)',
                    [text_parameter('agent_id', agent_id), text_parameter('scope_type', scope_type), integer_parameter('position', position), text_parameter('value', value)])

    constraints = record['constraints']
    identity = constraints['execution_identity']
    execute(client, args, '''INSERT INTO agent_registry.agent_execution_identities
        (agent_id, identity_type, mode, principal_ref, owner, credentials_notice)
        VALUES (:agent_id, :identity_type, :mode, :principal_ref, :owner, :credentials_notice)''',
        [text_parameter('agent_id', agent_id), text_parameter('identity_type', identity['type']),
         text_parameter('mode', identity['mode']), text_parameter('principal_ref', identity['principal_ref']),
         text_parameter('owner', identity['owner']), text_parameter('credentials_notice', identity['credentials'])])
    for policy_name, policy_type in (('invocation_policy', 'invocation'), ('permissions_policy', 'permissions')):
        for statement in constraints[policy_name]['Statement']:
            response = execute(client, args, '''INSERT INTO agent_registry.agent_policy_statements
                (agent_id, policy_type, sid, effect)
                VALUES (:agent_id, :policy_type, :sid, :effect)
                ON CONFLICT (agent_id, policy_type, sid) DO UPDATE SET
                    effect = EXCLUDED.effect
                RETURNING policy_statement_id''',
                [text_parameter('agent_id', agent_id), text_parameter('policy_type', policy_type),
                 text_parameter('sid', statement['Sid']), text_parameter('effect', statement['Effect']),
                ])
            statement_id = response['records'][0][0]['longValue']
            if policy_type == 'invocation':
                for role in statement.get('Principal', {}).get('DtccRole', []):
                    role_id = upsert_lookup_id(client, args, 'roles', 'role_name', 'role_id', role)
                    execute(client, args, '''INSERT INTO agent_registry.policy_statement_roles
                        (policy_statement_id, role_id) VALUES (:statement_id, :role_id)''',
                            [integer_parameter('statement_id', statement_id), integer_parameter('role_id', role_id)])
            for action in string_list(statement['Action']):
                policy_action_id = upsert_lookup_id(client, args, 'policy_actions', 'action_pattern',
                                                     'policy_action_id', action)
                execute(client, args, '''INSERT INTO agent_registry.policy_statement_actions
                    (policy_statement_id, policy_action_id) VALUES (:statement_id, :policy_action_id)''',
                        [integer_parameter('statement_id', statement_id),
                         integer_parameter('policy_action_id', policy_action_id)])
                for resource in string_list(statement.get('Resource', '*')):
                    resource_id = upsert_lookup_id(client, args, 'resources', 'resource_pattern', 'resource_id', resource)
                    execute(client, args, '''INSERT INTO agent_registry.policy_statement_resources
                        (policy_statement_id, resource_id) VALUES (:statement_id, :resource_id)
                        ON CONFLICT DO NOTHING''',
                            [integer_parameter('statement_id', statement_id), integer_parameter('resource_id', resource_id)])
            for operator, values_by_key in statement.get('Condition', {}).items():
                for condition_key, value in values_by_key.items():
                    for expected_value in condition_values(value):
                        execute(client, args, '''INSERT INTO agent_registry.policy_conditions
                            (policy_statement_id, operator, condition_key, expected_value)
                            VALUES (:statement_id, :operator, :condition_key, :expected_value)''',
                                [integer_parameter('statement_id', statement_id), text_parameter('operator', operator),
                                 text_parameter('condition_key', condition_key),
                                 text_parameter('expected_value', str(expected_value))])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resource-arn', required=True); parser.add_argument('--secret-arn', required=True)
    parser.add_argument('--database', default='postgres'); parser.add_argument('--catalog', type=Path, default=DEFAULT_CATALOG)
    parser.add_argument('--profile', default=None); parser.add_argument('--region', default='us-east-2')
    parser.add_argument('--offset', type=int, default=0, help='Zero-based catalog offset for resumable batch runs.')
    parser.add_argument('--limit', type=int, default=None, help='Maximum number of records to materialize.')
    parser.add_argument('--agent-id', action='append', default=[],
                        help='Materialize one or more specific agent IDs instead of a catalog slice.')
    args = parser.parse_args()
    records = load_catalog(args.catalog)
    if any(record.get('schema_version') != '3.0' for record in records):
        raise ValueError('sync_v3_relations requires catalog records with schema_version 3.0')
    client = boto3.Session(profile_name=args.profile, region_name=args.region).client('rds-data')
    if args.agent_id:
        requested_ids = set(args.agent_id)
        selected_records = [record for record in records if record['identity']['id'] in requested_ids]
        missing_ids = requested_ids - {record['identity']['id'] for record in selected_records}
        if missing_ids:
            raise ValueError(f'Agent IDs not found in catalog: {sorted(missing_ids)}')
        positions = [records.index(record) + 1 for record in selected_records]
    else:
        selected_records = records[args.offset:None if args.limit is None else args.offset + args.limit]
        positions = range(args.offset + 1, args.offset + len(selected_records) + 1)
    for position, record in zip(positions, selected_records):
        print(f'materializing {position}/{len(records)}: {record["identity"]["id"]}', flush=True)
        synchronize_record(client, args, record)
    print(f'Relational v3 projections materialized for {len(selected_records)} agents.')


if __name__ == '__main__':
    main()
