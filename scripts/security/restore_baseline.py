"""Restore reviewed public schema only inside the dedicated Local Supabase."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from local_db import Blocked, LocalDB, SqlError
from review_baseline import findings, without_dollar_bodies
from baseline_metadata import validate_metadata


def validate_restore_text(text):
    outside_bodies = without_dollar_bodies(text)
    for line in outside_bodies.splitlines():
        if line.lstrip().startswith('\\') and not line.startswith(('\\restrict ', '\\unrestrict ')):
            raise Blocked('Unexpected psql command in baseline')
    if re.search(r'^\s*(BEGIN|COMMIT|ROLLBACK|CREATE\s+DATABASE|ALTER\s+SYSTEM)\b', outside_bodies, re.I | re.M):
        raise Blocked('Unexpected transaction or cluster command in baseline')


def local_restore_sql(db, text, metadata):
    if db.rows("SELECT current_setting('server_version_num')::int / 10000 AS major") != [
        {'major': metadata['postgres_major']}
    ]:
        raise Blocked('Local server major does not match the reviewed source')
    # A duplicate trigger/function may be owned by a different component. Leave
    # it intact and require a fresh Local Supabase instance in that case.
    if db.rows("SELECT 1 FROM pg_event_trigger WHERE evtname='ensure_rls' "
               "UNION ALL SELECT 1 WHERE to_regprocedure('public.rls_auto_enable()') IS NOT NULL"):
        raise Blocked('Local ensure_rls or public.rls_auto_enable already exists; use a fresh Local stack')
    public = db.rows("SELECT pg_get_userbyid(nspowner) AS owner FROM pg_namespace WHERE nspname='public'")
    if not public:
        return text
    if public != [{'owner': 'pg_database_owner'}]:
        raise Blocked('The existing local public schema has an unexpected owner')
    # A PostgreSQL bootstrap already provides public. Adapt the one dump header
    # statement in memory; keep the reviewed bytes and all function bodies intact.
    statement = r'^CREATE SCHEMA public;(?=\r?$)'
    if re.search(statement, text, re.M):
        if len(re.findall(statement, without_dollar_bodies(text), re.M)) != 1:
            raise Blocked('Unexpected public schema statement in baseline')
        text = re.sub(statement, 'CREATE SCHEMA IF NOT EXISTS public;', text, count=1, flags=re.M)
    # Supabase grants object access through its local role defaults before dump
    # statements run. Replay the reviewed explicit ACLs against the normal
    # PostgreSQL defaults. The subsequent dump restores reviewed role defaults.
    reset = "".join(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {role} IN SCHEMA public "
        f"REVOKE ALL ON {kind} FROM postgres, anon, authenticated, service_role;\n"
        for role in ('postgres', 'supabase_admin')
        for kind in ('TABLES', 'FUNCTIONS', 'SEQUENCES')
    )
    event = re.search(r'^CREATE EVENT TRIGGER ensure_rls .+;\r?$', text, re.M)
    if event and db.rows("SELECT rolsuper FROM pg_roles WHERE rolname='postgres'") == [{'rolsuper': False}]:
        # Local Supabase requires the trigger and its function owners to meet the
        # superuser check during creation. The temporary change is visible only
        # in this restore transaction and is reverted before it commits.
        reviewed_events = metadata.get('event_triggers') or []
        if not any(row['name'] == 'ensure_rls' and row['owner'] == 'postgres'
                   and row['function'] == 'public.rls_auto_enable' for row in reviewed_events):
            raise Blocked('Unexpected event trigger ownership in the reviewed bundle')
        text = (text[:event.start()] + 'ALTER ROLE postgres SUPERUSER;\n'
                + text[event.start():] + '\nALTER ROLE postgres NOSUPERUSER;\n')
    return reset + text


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--baseline', type=Path, required=True)
    p.add_argument('--review', type=Path, required=True)
    p.add_argument('--dependencies', type=Path, required=True)
    args = p.parse_args()
    raw = args.baseline.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    metadata_raw = args.dependencies.read_bytes()
    metadata_digest = hashlib.sha256(metadata_raw).hexdigest()
    metadata = json.loads(metadata_raw)
    validate_metadata(metadata)
    review = json.loads(args.review.read_text())
    if review.get('reviewed') is not True or review.get('sha256') != digest or review.get('metadata_sha256') != metadata_digest:
        raise Blocked('Missing manual approval for this exact baseline hash')
    if findings(raw.decode()) or findings(metadata_raw.decode()):
        raise Blocked('Baseline has review flags; do not automatically restore or commit it')
    db = LocalDB()
    db.preflight_auth()
    if db.rows("SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
               "WHERE n.nspname='public' AND c.relname LIKE 'math24_%'"):
        raise Blocked('Application objects already exist; use a fresh dedicated Local Supabase project')
    # A pg_dump file can contain psql commands. Review is mandatory; feed to psql,
    # but its own BEGIN/COMMIT and \connect commands must not escape this target.
    text = raw.decode()
    validate_restore_text(text)
    db.execute(local_restore_sql(db, text, metadata) + "\nSET LOCAL ROLE postgres; CREATE SCHEMA math24_security_harness;"
               "CREATE TABLE math24_security_harness.baseline (sha256 text NOT NULL, metadata_sha256 text NOT NULL, verified boolean NOT NULL DEFAULT false);"
               "INSERT INTO math24_security_harness.baseline (sha256, metadata_sha256) VALUES ('" + digest + "','" + metadata_digest + "')",
               restoring=True)
    db.preflight_auth()
    print('Reviewed baseline restored locally; marker SHA-256:', digest)
    print('This proves restore only, not RPC/RLS correctness. Run the security suite next.')


if __name__ == '__main__':
    try:
        main()
    except (Blocked, SqlError, OSError, ValueError, TypeError, KeyError) as e:
        raise SystemExit('BLOCKED: ' + str(e))
