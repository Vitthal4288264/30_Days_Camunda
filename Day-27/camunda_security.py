"""Plan or apply the access model of the order services: roles, authorizations and one tenant (Camunda 8.10).

Standard library only. `plan` needs no cluster. `apply --dry-run` shows every request and sends none. A real `apply`
changes who may do what in the cluster, so it refuses to run without --yes.

    python tools/camunda_security.py plan
    python tools/camunda_security.py apply --assign order-worker=orders-worker --assign order-api=orders-api --dry-run
    python tools/camunda_security.py apply --assign order-worker=orders-worker --tenant acme --yes

The idea is least privilege (day 27 notes): one role per kind of caller, each role holding only the permissions that
caller's requests need, and each client (an OAuth2 client id of your identity provider) holding only the roles it
needs. The roles, the permissions and the reason for each are in ROLES below. The process ids are checked against the
BPMN models of this repository, because the cluster does not check them: per the 8.10 authorizations page it does not
validate that the resource of an authorization exists, so a typo would create an authorization that never matches.

The requests follow the 8.10 Orchestration Cluster REST API pages (create authorization, create role, assign role to
client, create tenant, assign client to tenant). Nothing here was run against a cluster. What a second `apply` does
(a role that exists already) is not documented in a way I verified, so apply stops at the first request that fails
and says which ones went through.

Settings come from the environment, the same ones as tools/camunda_ops.py (see .env.example):
CAMUNDA_REST_URL, CAMUNDA_ACCESS_TOKEN, or CAMUNDA_USERNAME with CAMUNDA_PASSWORD. The caller needs ROLE:CREATE,
ROLE:UPDATE, AUTHORIZATION:CREATE and, with --tenant, TENANT:CREATE and TENANT:UPDATE.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from camunda_ops import Client, OpsError, settings

# The values the 8.10 "create authorization" page lists for resourceType and permissionTypes (read 2026-12-24).
RESOURCE_TYPES = frozenset({
    "AUDIT_LOG", "AUTHORIZATION", "BACKUP", "BATCH", "CLUSTER_VARIABLE", "COMPONENT", "DECISION_DEFINITION",
    "DECISION_REQUIREMENTS_DEFINITION", "DOCUMENT", "EXPORTER", "EXPRESSION", "GLOBAL_LISTENER", "GROUP",
    "MAPPING_RULE", "MESSAGE", "PROBE", "PROCESS_DEFINITION", "RESOURCE", "ROLE", "SECRET", "SYSTEM", "TENANT", "USER",
    "USER_TASK",
})
PERMISSION_TYPES = frozenset({
    "ACCESS", "ANSWER", "CANCEL_PROCESS_INSTANCE", "CLAIM", "CLAIM_USER_TASK", "COMPLETE", "COMPLETE_USER_TASK", "CREATE",
    "CREATE_BATCH_OPERATION_CANCEL_PROCESS_INSTANCE", "CREATE_BATCH_OPERATION_DELETE_DECISION_DEFINITION",
    "CREATE_BATCH_OPERATION_DELETE_DECISION_INSTANCE", "CREATE_BATCH_OPERATION_DELETE_PROCESS_DEFINITION",
    "CREATE_BATCH_OPERATION_DELETE_PROCESS_INSTANCE", "CREATE_BATCH_OPERATION_MIGRATE_PROCESS_INSTANCE",
    "CREATE_BATCH_OPERATION_MODIFY_PROCESS_INSTANCE", "CREATE_BATCH_OPERATION_RESOLVE_INCIDENT",
    "CREATE_BATCH_OPERATION_SUSPEND_PROCESS_INSTANCE", "CREATE_BATCH_OPERATION_UPDATE_JOB", "CREATE_DECISION_INSTANCE",
    "CREATE_PROCESS_INSTANCE", "CREATE_TASK_LISTENER", "DELETE", "DELETE_DECISION_INSTANCE", "DELETE_DRD", "DELETE_FORM",
    "DELETE_PROCESS", "DELETE_PROCESS_INSTANCE", "DELETE_RESOURCE", "DELETE_TASK_LISTENER", "EVALUATE",
    "MODIFY_PROCESS_INSTANCE", "PAUSE", "READ", "READ_DECISION_DEFINITION", "READ_DECISION_INSTANCE", "READ_JOB_METRIC",
    "READ_PROCESS_DEFINITION", "READ_PROCESS_INSTANCE", "READ_USAGE_METRIC", "READ_USER_TASK", "READ_TASK_LISTENER",
    "RESTORE", "REVEAL", "SUSPEND_PROCESS_DEFINITION", "SUSPEND_PROCESS_INSTANCE", "UPDATE", "UPDATE_PROCESS_INSTANCE",
    "UPDATE_USER_TASK", "UPDATE_TASK_LISTENER",
})

# These two rules are the tool's own, chosen to be narrower than anything the cluster accepts. The 8.10 pages I read do
# not state the rules for role ids or client ids, so I did not verify what the cluster itself allows.
ROLE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,30}")
CLIENT_ID = re.compile(r"[A-Za-z0-9._~@+-]{1,128}")
# Tenant ids: letters, digits, "-", "_" and "." only, at most 31 characters, and <default> is reserved (8.10 multi-tenancy page).
TENANT_ID = re.compile(r"[A-Za-z0-9._-]{1,31}")


@dataclass(frozen=True)
class Grant:
    """One authorization: these permissions on this resource."""

    resource_type: str
    resource_id: str
    permissions: tuple[str, ...]
    why: str

    def __post_init__(self):
        if self.resource_type not in RESOURCE_TYPES:
            raise ValueError(f"unknown resource type {self.resource_type}")
        if not self.permissions or any(p not in PERMISSION_TYPES for p in self.permissions):
            raise ValueError(f"unknown permission in {self.permissions}")
        if not self.resource_id or self.resource_id != self.resource_id.strip():
            raise ValueError("the resource id must not be empty or start or end with spaces")
        # The 8.10 resource table: CREATE on RESOURCE exists for the wildcard only.
        if self.resource_type == "RESOURCE" and "CREATE" in self.permissions and self.resource_id != "*":
            raise ValueError("CREATE on RESOURCE takes the resource id *")


@dataclass(frozen=True)
class Role:
    role_id: str
    name: str
    description: str
    grants: tuple[Grant, ...]

    def __post_init__(self):
        if not ROLE_ID.fullmatch(self.role_id):
            raise ValueError(f"bad role id {self.role_id!r}")


# Job workers: activate, complete, fail and throw an error for jobs of these processes. The 8.10 authorizations page
# names UPDATE_PROCESS_INSTANCE on PROCESS_DEFINITION for a worker, and the endpoint pages for activate, complete, fail
# and throw error each list that same permission. Activation only returns jobs the caller may work, so a worker
# without it gets an empty answer instead of an error (per the activate jobs page: results are filtered).
WORKER_PROCESSES = ("order-fulfillment", "customer-validation")
# The Python API starts the customer validation process (python/src/camunda30/api.py, PROCESS_ID).
API_PROCESSES = ("customer-validation",)
# tools/cancel_order.py starts and cancels orders and starts refunds.
OPERATOR_START = ("order-with-cancellation", "payment-refund")
OPERATOR_CANCEL = ("order-with-cancellation",)

ROLES: tuple[Role, ...] = (
    Role("order-worker", "Order job workers",
         "The Python and Java workers of the order processes: validate-customer, reserve-inventory, process-payment.",
         tuple(Grant("PROCESS_DEFINITION", process, ("UPDATE_PROCESS_INSTANCE",),
                     "activate, complete, fail and throw an error for the jobs of this process")
               for process in WORKER_PROCESSES)),
    Role("order-api", "Order API",
         "The FastAPI service that starts a customer validation for a request.",
         tuple(Grant("PROCESS_DEFINITION", process, ("CREATE_PROCESS_INSTANCE",), "start an instance of this process")
               for process in API_PROCESSES)),
    Role("order-operator", "Order operators",
         "People or scripts that start and cancel orders and start refunds (tools/cancel_order.py, not terminate).",
         tuple(Grant("PROCESS_DEFINITION", process, ("CREATE_PROCESS_INSTANCE",), "start an instance of this process")
               for process in OPERATOR_START)
         + tuple(Grant("PROCESS_DEFINITION", process, ("UPDATE_PROCESS_INSTANCE",),
                       "the cancel message is correlated to a running instance of this process; the docs name "
                       "UPDATE_PROCESS_INSTANCE for a message that reaches a running instance, but this one starts an "
                       "event subprocess, a case the page does not spell out (not verified)")
                 for process in OPERATOR_CANCEL)),
    Role("order-deployer", "Order deployers",
         "A deployment pipeline. Creating a resource lets its holder run new code in the cluster (docs warning), so "
         "give this role to a pipeline identity, never to an application.",
         (Grant("RESOURCE", "*", ("CREATE",), "deploy BPMN, DMN and form files (the permission exists for * only)"),)),
)
ROLES_BY_ID = {role.role_id: role for role in ROLES}


# ---- checking the process ids against the models of this repository ------------------------------------------------


def model_folders() -> list[Path]:
    """Where the BPMN files are: bpmn/ above tools/, bpmn/ next to this file, or this file's own folder (a Day-N snapshot)."""
    here = Path(__file__).resolve().parent
    return [folder for folder in (here.parent / "bpmn", here / "bpmn", here) if any(folder.glob("*.bpmn"))]


def process_ids(folders: list[Path] | None = None) -> set[str]:
    """Every <bpmn:process id> found in the BPMN files of the given folders (default: model_folders())."""
    found: set[str] = set()
    for folder in model_folders() if folders is None else folders:
        for path in sorted(folder.glob("*.bpmn")):
            try:
                root = ET.parse(path).getroot()
            except ET.ParseError:
                continue  # a broken file is the validator's business, not this tool's
            found.update(el.get("id") for el in root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}process")
                         if el.get("id"))
    return found


def unknown_processes(roles: list[Role], known: set[str]) -> list[str]:
    """Process ids named by a grant that no model defines. Empty means every id is a real process of the models."""
    return sorted({grant.resource_id for role in roles for grant in role.grants
                   if grant.resource_type == "PROCESS_DEFINITION" and grant.resource_id != "*" and grant.resource_id not in known})


# ---- the requests ------------------------------------------------------------------------------------------------


def _quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def parse_assignment(text: str) -> tuple[str, str]:
    """`role=client` into (role id, client id). Both are checked, and the role must be one of ROLES."""
    role_id, sep, client_id = text.partition("=")
    if not sep or role_id not in ROLES_BY_ID:
        raise OpsError(f"--assign takes ROLE=CLIENT_ID with a role of: {', '.join(ROLES_BY_ID)}")
    if not CLIENT_ID.fullmatch(client_id):
        raise OpsError(f"the client id for {role_id} must be 1 to 128 of letters, digits and . _ ~ @ + -")
    return role_id, client_id


def tenant_id_checked(tenant_id: str) -> str:
    if not TENANT_ID.fullmatch(tenant_id):
        raise OpsError("the tenant id must be 1 to 31 of letters, digits, dot, dash and underscore ('<default>' is reserved)")
    return tenant_id


def create_tenant_request(tenant_id: str, name: str | None) -> tuple[str, str, dict]:
    tenant_id = tenant_id_checked(tenant_id)
    return "POST", "/tenants", {"tenantId": tenant_id, "name": name or tenant_id, "description": "created by tools/camunda_security.py"}


def assign_tenant_requests(tenant_id: str, clients: list[str]) -> list[tuple[str, str, None]]:
    tenant_id = tenant_id_checked(tenant_id)
    return [("PUT", f"/tenants/{_quote(tenant_id)}/clients/{_quote(client)}", None) for client in clients]


def requests_for(assignments: list[tuple[str, str]], tenant: str | None = None,
                 tenant_name: str | None = None) -> list[tuple[str, str, dict | None]]:
    """Every request of an apply, in the order they must be sent: tenant, roles, authorizations, role assignments, tenant assignments."""
    if not assignments:
        raise OpsError("nothing to do: give at least one --assign ROLE=CLIENT_ID")
    if len(set(assignments)) != len(assignments):
        raise OpsError("the same --assign was given twice")
    wanted = [role for role in ROLES if role.role_id in {r for r, _ in assignments}]
    clients = sorted({client for _, client in assignments})
    requests: list[tuple[str, str, dict | None]] = []
    if tenant is not None:
        requests.append(create_tenant_request(tenant, tenant_name))
    for role in wanted:
        requests.append(("POST", "/roles", {"roleId": role.role_id, "name": role.name, "description": role.description}))
    for role in wanted:
        for grant in role.grants:
            requests.append(("POST", "/authorizations", {
                "ownerId": role.role_id, "ownerType": "ROLE", "resourceType": grant.resource_type,
                "resourceId": grant.resource_id, "permissionTypes": list(grant.permissions)}))
    for role_id, client in assignments:
        requests.append(("PUT", f"/roles/{_quote(role_id)}/clients/{_quote(client)}", None))
    if tenant is not None:
        requests += assign_tenant_requests(tenant, clients)
    return requests


def describe(roles: list[Role]) -> str:
    lines = []
    for role in roles:
        lines.append(f"{role.role_id}  ({role.name})")
        lines.append(f"    {role.description}")
        for grant in role.grants:
            lines.append(f"    {grant.resource_type} {grant.resource_id}: {', '.join(grant.permissions)}  -- {grant.why}")
    return "\n".join(lines)


# ---- the command line --------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="camunda_security.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="show the roles and what each may do, send nothing")
    plan.add_argument("--json", action="store_true", help="print the roles as JSON")
    apply = sub.add_parser("apply", help="create the roles, their authorizations and the assignments")
    apply.add_argument("--assign", action="append", default=[], metavar="ROLE=CLIENT_ID",
                       help=f"give a client a role (one of: {', '.join(ROLES_BY_ID)}); repeat for more")
    apply.add_argument("--tenant", help="also create this tenant and assign every client to it")
    apply.add_argument("--tenant-name", help="display name of the tenant (default: the tenant id)")
    apply.add_argument("--dry-run", action="store_true", help="show the requests, send nothing, no cluster needed")
    apply.add_argument("--yes", action="store_true", help="confirm that this changes who may do what in the cluster")
    apply.add_argument("--skip-model-check", action="store_true",
                       help="do not compare the process ids with the BPMN models (use when the models are not here)")
    return parser


def check_models(roles: list[Role], skip: bool) -> None:
    if skip:
        return
    known = process_ids()
    if not known:
        raise OpsError("no BPMN models found to check the process ids against. Run from the repository, or add --skip-model-check.")
    missing = unknown_processes(roles, known)
    if missing:
        raise OpsError("these process ids are in no model, and the cluster would not notice: " + ", ".join(missing))


def run_plan(args: argparse.Namespace, out) -> int:
    check_models(list(ROLES), skip=False)
    if args.json:
        print(json.dumps([{"roleId": r.role_id, "name": r.name, "description": r.description,
                           "grants": [{"resourceType": g.resource_type, "resourceId": g.resource_id,
                                       "permissionTypes": list(g.permissions), "why": g.why} for g in r.grants]}
                          for r in ROLES], indent=2), file=out)
    else:
        print(describe(list(ROLES)), file=out)
    return 0


def run_apply(args: argparse.Namespace, client: Client | None, base: str, out) -> int:
    assignments = [parse_assignment(text) for text in args.assign]
    requests = requests_for(assignments, args.tenant, args.tenant_name)
    check_models([ROLES_BY_ID[r] for r, _ in assignments], args.skip_model_check)
    if args.dry_run:
        print(f"dry run, nothing sent. {len(requests)} requests:", file=out)
        for method, path, body in requests:
            print(f"{method} {base}{path}" + ("" if body is None else " " + json.dumps(body)), file=out)
        return 0
    if not args.yes:
        raise OpsError("apply changes who may do what in the cluster. Look at it with --dry-run, then add --yes.")
    assert client is not None
    for done, (method, path, body) in enumerate(requests):
        try:
            client.call(method, path, body)
        except OpsError as err:
            print(f"stopped at request {done + 1} of {len(requests)} ({method} {path}): {err}", file=sys.stderr)
            print(f"the first {done} went through. Nothing was undone.", file=sys.stderr)
            return 1
    print(f"ok, {len(requests)} requests sent", file=out)
    return 0


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, client: Client | None = None, out=None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        if args.command == "plan":
            return run_plan(args, out)
        base, headers = settings(os.environ if env is None else env)
        return run_apply(args, client or (None if args.dry_run else Client(base, headers)), base, out)
    except OpsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
