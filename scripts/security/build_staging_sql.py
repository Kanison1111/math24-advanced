"""Render Dashboard-ready staging SQL from the reviewed PR #24 migration sources."""

import argparse
from pathlib import Path
import re
import sys

MIGRATIONS = Path(__file__).resolve().parents[2] / "docs/backend/migrations"
STAGING = MIGRATIONS / "staging"
LOCAL = (
    "local-lobby-hardening.sql",
    "local-ranking-projection.sql",
    "local-join-admission.sql",
    "local-authoritative-match.sql",
    "local-classroom-release.sql",
)
CLIENTS = "PUBLIC, anon, authenticated, service_role"
PUBLIC_TABLES = ("math24_rooms", "math24_room_members", "math24_join_limits")
PRIVATE_TABLES = (
    "create_limits", "results", "admission_budget", "join_invites", "puzzle_bank", "room_puzzles",
)
# Dependent routine signatures precede their dependencies for the empty-schema undo.
PUBLIC_RPC = {
    "math24_match_snapshot(uuid)": "authenticated",
    "math24_issue_invite(uuid)": "authenticated",
    "math24_issue_invites(uuid,integer)": "authenticated",
    "math24_create_room(text,integer,integer,text,text,text,integer,integer,integer)": "authenticated",
    "math24_create_room(text,integer,integer,text,text,text,integer,integer,integer,text)": "authenticated",
    "math24_join_room(text,text)": "authenticated",
    "math24_join_room(text,text,text)": "authenticated",
    "math24_leave_room(uuid)": "authenticated",
    "math24_set_ready(uuid,boolean)": "authenticated",
    "math24_start_room(uuid)": "authenticated",
    "math24_finish_room(uuid)": "authenticated",
    "math24_read_ranking(uuid)": "authenticated",
    "math24_seed_puzzles(jsonb)": "service_role",
    "math24_match_state(uuid,uuid)": "service_role",
    "math24_match_apply(uuid,uuid,integer,text)": "service_role",
    "math24_is_member(uuid)": "authenticated",
}
LOCAL_GUARD = re.compile(
    r"\A(?:-- [^\n]*\n)+DO \$\$\nBEGIN\n"
    r"  IF NOT EXISTS \(SELECT 1 FROM math24_security_harness\.baseline WHERE verified\)"
    r".*?\nEND;?\n\$\$;\n\n",
    re.S,
)
PLATFORM_REVOKE = (
    "-- Revocation preserves event-trigger invocation. Verify with scratch DDL on Local.\n"
    "REVOKE EXECUTE ON FUNCTION public.rls_auto_enable() FROM PUBLIC, anon, authenticated;\n"
)


def migration_body(name):
    text = (MIGRATIONS / name).read_text()
    text, removed = LOCAL_GUARD.subn("", text, count=1)
    if removed != 1 or "math24_security_harness" in text:
        raise ValueError(f"{name}: unrecognized Local guard")
    if name == "local-lobby-hardening.sql":
        if text.count(PLATFORM_REVOKE) != 1:
            raise ValueError(f"{name}: unrecognized platform-trigger change")
        text = text.replace(PLATFORM_REVOKE, "")
    if "rls_auto_enable" in text or "ensure_rls" in text:
        raise ValueError(f"{name}: migration touches an existing platform object")
    return text.removesuffix("NOTIFY pgrst, 'reload schema';\n").rstrip()


def qualify(schema, names):
    return ",\n  ".join(f"{schema}.{name}" for name in names)


def revocations():
    return f"""REVOKE ALL ON TABLE {qualify("public", PUBLIC_TABLES)}
  FROM {CLIENTS};
REVOKE ALL ON FUNCTION {qualify("public", PUBLIC_RPC)}
  FROM {CLIENTS};
REVOKE ALL ON SCHEMA math24_private FROM {CLIENTS};
REVOKE ALL ON ALL TABLES IN SCHEMA math24_private FROM {CLIENTS};
REVOKE ALL ON ALL SEQUENCES IN SCHEMA math24_private FROM {CLIENTS};
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA math24_private FROM {CLIENTS};"""


def grants():
    statements = ["GRANT SELECT ON TABLE public.math24_rooms, public.math24_room_members TO authenticated;"]
    for role in ("authenticated", "service_role"):
        functions = [name for name, grantee in PUBLIC_RPC.items() if grantee == role]
        statements.append(f"GRANT EXECUTE ON FUNCTION {qualify('public', functions)}\n  TO {role};")
    return "\n".join(statements)


def audit():
    values = ",\n    ".join(f"('public.{name}', '{role}')" for name, role in PUBLIC_RPC.items())
    template = (STAGING / "parts/audit.sql").read_text()
    if template.count("-- PUBLIC RPC MANIFEST") != 1 or template.count("$RPC_COUNT") != 1:
        raise ValueError("Unrecognized audit manifest placeholder")
    return template.replace("-- PUBLIC RPC MANIFEST", values).replace("$RPC_COUNT", str(len(PUBLIC_RPC))).rstrip()


def transaction(sections):
    start = """BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = pg_catalog;
SELECT pg_catalog.pg_advisory_xact_lock(1625564631, 24);"""
    return "\n\n".join([start, *sections, "NOTIFY pgrst, 'reload schema';", "COMMIT;"])


def artifacts():
    bootstrap = (STAGING / "parts/bootstrap.sql").read_text().rstrip()
    preflight = (STAGING / "00-preflight.sql").read_text().rstrip()
    drop_guard = (STAGING / "parts/remove-empty.sql").read_text().rstrip()
    private_rls = "\n".join(f"ALTER TABLE math24_private.{name} ENABLE ROW LEVEL SECURITY;" for name in PRIVATE_TABLES)
    bodies = [f"-- {name}\n{migration_body(name)}" for name in LOCAL]
    drop_rpc = [
        f"DROP FUNCTION public.{name};" for name in PUBLIC_RPC if name != "math24_is_member(uuid)"
    ]
    drop_private = [
        "DROP FUNCTION math24_private.settle_match(public.math24_rooms, timestamptz);",
        f"DROP TABLE {qualify('math24_private', PRIVATE_TABLES)};",
        "DROP SCHEMA math24_private;",
    ]
    drop_public = [
        "DROP TABLE public.math24_room_members, public.math24_join_limits, public.math24_rooms;",
        "DROP FUNCTION public.math24_is_member(uuid);",
    ]
    return {
        "10-install.sql": transaction([preflight, bootstrap, *bodies, private_rls, revocations(), grants(), audit()]),
        "20-verify.sql": audit(),
        "90-disable-access.sql": transaction([revocations()]),
        "91-restore-access.sql": transaction([revocations(), grants(), audit()]),
        "99-remove-empty.sql": transaction([drop_guard, "\n".join(drop_rpc + drop_private + drop_public)]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check versioned artifacts without writing files")
    args = parser.parse_args()
    different = []
    for name, text in artifacts().items():
        path = STAGING / name
        rendered = "-- Generated by scripts/security/build_staging_sql.py.\n\n" + text + "\n"
        if args.check:
            if not path.exists() or path.read_text() != rendered:
                different.append(name)
        else:
            path.write_text(rendered)
    if different:
        print("Stale staging artifacts: " + ", ".join(different), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
