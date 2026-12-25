#!/usr/bin/env python3
"""Day 29: check the deployment files of the order management system against the rules of docs/day29_production_deployment.md.

It reads deploy/kubernetes/order-services (the workloads, the namespace, the network policies), deploy/kubernetes/camunda
(the Helm values of the Orchestration Cluster release) and deploy/compose (the single-host alternative), and reports every
rule that does not hold. It starts nothing: no cluster, no helm, no Docker daemon. Where the rules come from:

* "restricted" Pod Security Standards (kubernetes.io, read 2026-12-26): no privilege escalation, non-root, a seccomp profile,
  capabilities dropped (only NET_BIND_SERVICE may be added back), only the allowed volume types, no host namespaces.
* "Harden Camunda Helm releases for production" (docs.camunda.io 8.10): secrets from existing Secrets, no service account
  token, a pod disruption budget, ScheduleAnyway for topology spread, index replicas of at least one in a multi-node setup,
  an odd replication factor not larger than the cluster.
* The repository itself: the order services keep their stock inside the process (Java) or in a file on the pod's volume
  (Python), so there must be exactly one replica and the old pod must stop before the new one starts.
  The limits of memory (request equals limit), the image tag rule and the grace period are my rules, not the docs'.

What it cannot say: whether the manifests apply, whether a chart renders from these values, whether an image starts.
`--require-schema` adds the offline schema check of the `kubernetes-validate` package (needs `pip install kubernetes-validate`).

    python tools/validate_deploy.py
    python tools/validate_deploy.py --require-schema
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

try:  # optional: the schema check is skipped, with a warning, when the package is missing
    import kubernetes_validate
except ImportError:  # pragma: no cover - exercised through the monkeypatched test
    kubernetes_validate = None

NAMESPACE = "order-services"
PART_OF = {"app.kubernetes.io/part-of": "order-management"}
WORKLOADS = ("Deployment", "StatefulSet")
RESTRICTED_VOLUMES = {"configMap", "csi", "downwardAPI", "emptyDir", "ephemeral", "persistentVolumeClaim", "projected", "secret"}
ALLOWED_ADDED_CAPABILITIES = {"NET_BIND_SERVICE"}
WORKER_EGRESS_PORTS = {53, 8080, 26500, 443}
PRIVATE_RANGES = {"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"}
PLACEHOLDER_TAG = "REPLACE_WITH_BUILD_TAG"
SECRET_NAME = re.compile(r"(?:SECRET|PASSWORD|TOKEN|API_?KEY|PRIVATE_?KEY)$", re.I)
SECRET_PATH_PREFIX = "/run/secrets/"
MIN_GRACE_SECONDS = 30  # mine: the JVM check of the day 14 CI job allows 20 s to end on SIGTERM; 30 leaves room
CLUSTER_HOST_SUFFIXES = (".svc", ".svc.cluster.local")
UNITS = {"": 1, "k": 10**3, "m": 10**6, "g": 10**9, "ki": 1024, "mi": 1024**2, "gi": 1024**3}


# ---- small helpers ----------------------------------------------------------------------------------------------------
def get(data: Any, path: str, default: Any = None) -> Any:
    """data["a"]["b"] for "a.b", or the default when a step is missing."""
    for part in path.split("."):
        if not isinstance(data, dict) or part not in data:
            return default
        data = data[part]
    return data


def load_docs(path: Path) -> list[dict]:
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if isinstance(d, dict)]


def memory_bytes(value: Any) -> float | None:
    """A Kubernetes memory quantity ("256Mi", "1Gi", "1g", 268435456) in bytes."""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([kKmMgG]i?)?", str(value).strip())
    if not match:
        return None
    return float(match.group(1)) * UNITS[(match.group(2) or "").lower()]


def seconds(value: Any) -> float | None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)?", str(value).strip())
    if not match:
        return None
    return float(match.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600, None: 1}[match.group(2)]


def host_of(url: str) -> str:
    return urlparse(url).hostname or ""


def is_cluster_host(host: str) -> bool:
    return host.endswith(CLUSTER_HOST_SUFFIXES)


def placeholders(root: Path) -> int:
    """How many places still hold a value you have to replace: example.com hosts and the build tag."""
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in (".yaml", ".yml", ".example") or path.name == ".env.example":
            body = path.read_text(encoding="utf-8")
            count += len(re.findall(r"example\.com|" + PLACEHOLDER_TAG, body))
    return count


# ---- Kubernetes: workloads -------------------------------------------------------------------------------------------
def _check_secret_settings(where: str, settings: dict, problems: list[str]) -> None:
    """A secret never sits in a plain setting. Only a path under /run/secrets/ may be named, in a *_FILE setting."""
    for key, value in settings.items():
        key = str(key)
        if key.endswith("_FILE"):
            if not str(value).startswith(SECRET_PATH_PREFIX):
                problems.append(f"{where}: {key} must point under {SECRET_PATH_PREFIX}, not {value!r}")
        elif SECRET_NAME.search(key):
            problems.append(f"{where}: {key} holds a literal value; a secret comes from a Secret (secretKeyRef or a mounted file)")


def _check_urls(where: str, settings: dict, problems: list[str]) -> bool:
    """http:// is for addresses inside the cluster only. Returns whether any address is plain http."""
    plain = False
    for key, value in settings.items():
        text = str(value)
        if re.match(r"https?://", text):
            if text.startswith("http://"):
                plain = True
                if not is_cluster_host(host_of(text)):
                    problems.append(f"{where}: {key} is plain http to {host_of(text)}, which is outside the cluster")
    return plain


def _effective(container: dict, pod: dict, key: str) -> Any:
    value = get(container, f"securityContext.{key}")
    return value if value is not None else get(pod, f"securityContext.{key}")


def check_container(where: str, container: dict, pod: dict, problems: list[str]) -> None:
    image = str(container.get("image", ""))
    tag = image.rsplit(":", 1)[1] if re.search(r":[^/]+$", image) else None
    if "@sha256:" not in image and (tag is None or tag == "latest"):
        problems.append(f"{where}: the image {image!r} has no tag or digest, or uses latest")
    if get(container, "securityContext.privileged"):
        problems.append(f"{where}: privileged container")
    if get(container, "securityContext.allowPrivilegeEscalation") is not False:
        problems.append(f"{where}: allowPrivilegeEscalation must be false")
    if get(container, "securityContext.readOnlyRootFilesystem") is not True:
        problems.append(f"{where}: readOnlyRootFilesystem must be true")
    if _effective(container, pod, "runAsNonRoot") is not True:
        problems.append(f"{where}: runAsNonRoot must be true")
    user = _effective(container, pod, "runAsUser")
    if not isinstance(user, int) or user == 0:
        problems.append(f"{where}: runAsUser must be a non-zero number")
    seccomp = _effective(container, pod, "seccompProfile")
    if not isinstance(seccomp, dict) or seccomp.get("type") not in ("RuntimeDefault", "Localhost"):
        problems.append(f"{where}: seccompProfile must be RuntimeDefault or Localhost")
    if "ALL" not in (get(container, "securityContext.capabilities.drop") or []):
        problems.append(f"{where}: capabilities.drop must contain ALL")
    added = set(get(container, "securityContext.capabilities.add") or []) - ALLOWED_ADDED_CAPABILITIES
    if added:
        problems.append(f"{where}: capabilities {sorted(added)} may not be added back (only NET_BIND_SERVICE)")
    for kind in ("requests", "limits"):
        for resource in ("cpu", "memory"):
            if not get(container, f"resources.{kind}.{resource}"):
                problems.append(f"{where}: resources.{kind}.{resource} is not set")
    request, limit = (memory_bytes(get(container, f"resources.{k}.memory")) for k in ("requests", "limits"))
    if request is not None and limit is not None and request != limit:
        problems.append(f"{where}: the memory request must equal the memory limit")
    for port in container.get("ports") or []:
        if port.get("hostPort"):
            problems.append(f"{where}: hostPort is not allowed")
    _check_secret_settings(f"{where} env", {e["name"]: e["value"] for e in container.get("env") or [] if "value" in e}, problems)


def check_workload(path: Path, docs: list[dict], problems: list[str]) -> dict:
    """The rules for the one Deployment or StatefulSet of a file and the ConfigMap and Service beside it."""
    name = path.name
    workloads = [d for d in docs if d.get("kind") in WORKLOADS]
    if len(workloads) != 1:
        problems.append(f"{name}: expected exactly one Deployment or StatefulSet, found {len(workloads)}")
        return {}
    workload = workloads[0]
    kind, spec = workload["kind"], workload.get("spec", {})
    pod = get(spec, "template.spec", {})
    labels = get(spec, "template.metadata.labels", {}) or {}
    where = f"{name} {kind}/{get(workload, 'metadata.name')}"
    if get(workload, "metadata.namespace") != NAMESPACE:
        problems.append(f"{where}: namespace must be {NAMESPACE}")
    if spec.get("replicas") != 1:
        problems.append(f"{where}: replicas must be 1, the stock lives in the process or on the pod's volume")
    if kind == "Deployment" and get(spec, "strategy.type") != "Recreate":
        problems.append(f"{where}: a Deployment must use strategy Recreate, so two pods never take jobs together")
    if kind == "StatefulSet" and get(spec, "updateStrategy.type", "RollingUpdate") != "RollingUpdate":
        problems.append(f"{where}: a StatefulSet must roll one pod at a time")
    for key, value in PART_OF.items():
        if labels.get(key) != value:
            problems.append(f"{where}: the pod label {key}={value} is missing; the network policy selects on it")
    for key, value in (get(spec, "selector.matchLabels", {}) or {}).items():
        if labels.get(key) != value:
            problems.append(f"{where}: selector label {key} does not match the pod template")
    if pod.get("automountServiceAccountToken") is not False:
        problems.append(f"{where}: automountServiceAccountToken must be false")
    for flag in ("hostNetwork", "hostPID", "hostIPC"):
        if pod.get(flag):
            problems.append(f"{where}: {flag} is not allowed")
    grace = pod.get("terminationGracePeriodSeconds")
    if not isinstance(grace, int) or grace < MIN_GRACE_SECONDS:
        problems.append(f"{where}: terminationGracePeriodSeconds must be set to at least {MIN_GRACE_SECONDS}")
    containers = pod.get("containers") or []
    if not containers:
        problems.append(f"{where}: no containers")
    for container in containers:
        check_container(f"{where} container {container.get('name')}", container, pod, problems)
    claims = {t["metadata"]["name"] for t in spec.get("volumeClaimTemplates") or []}
    volumes = {v["name"]: v for v in pod.get("volumes") or []}
    for volume in volumes.values():
        kinds = set(volume) - {"name"}
        if not kinds <= RESTRICTED_VOLUMES:
            problems.append(f"{where}: volume {volume['name']} uses {sorted(kinds - RESTRICTED_VOLUMES)}, not allowed by the restricted profile")
        if "emptyDir" in volume and "sizeLimit" not in volume["emptyDir"]:
            problems.append(f"{where}: emptyDir {volume['name']} has no sizeLimit")
    for container in containers:
        for mount in container.get("volumeMounts") or []:
            if mount["name"] not in volumes and mount["name"] not in claims:
                problems.append(f"{where}: mount {mount['name']} has no volume")

    config = next((d for d in docs if d.get("kind") == "ConfigMap"), None)
    data = (config or {}).get("data", {}) or {}
    refs = [get(ref, "configMapRef.name") for c in containers for ref in c.get("envFrom") or []]
    if config is None or get(config, "metadata.name") not in refs:
        problems.append(f"{where}: the workload does not read its settings from the ConfigMap of the file")
    _check_secret_settings(f"{name} ConfigMap", data, problems)
    plain = _check_urls(f"{name} ConfigMap", data, problems)
    if str(data.get("CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS", "")).lower() == "true" and not plain:
        problems.append(f"{name} ConfigMap: CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS is on but no address needs it")
    if plain and str(data.get("CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS", "")).lower() != "true" and "CAMUNDA_REST_ADDRESS" in data:
        problems.append(f"{name} ConfigMap: the Python client refuses credentials over http unless CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS is true")
    drain = data.get("ORDER_APP_DRAIN_SECONDS")
    if drain is not None and (not isinstance(grace, int) or float(drain) >= grace):
        problems.append(f"{where}: terminationGracePeriodSeconds must be larger than ORDER_APP_DRAIN_SECONDS ({drain})")
    database = data.get("INVENTORY_DB")
    if database:
        persistent = {m["mountPath"] for c in containers for m in c.get("volumeMounts") or []
                      if m["name"] in claims or "persistentVolumeClaim" in volumes.get(m["name"], {})}
        if not any(str(database).startswith(p.rstrip("/") + "/") for p in persistent):
            problems.append(f"{where}: INVENTORY_DB {database} is not on a volume that survives a restart")
    for doc in docs:
        if doc.get("kind") == "Secret":
            problems.append(f"{name}: a Secret object ({get(doc, 'metadata.name')}) must not be committed")
        if get(doc, "metadata.namespace") not in (NAMESPACE, None):
            problems.append(f"{name}: {doc.get('kind')}/{get(doc, 'metadata.name')} is in namespace {get(doc, 'metadata.namespace')}")
    for doc in docs:
        if doc.get("kind") == "Service":
            for key, value in (get(doc, "spec.selector", {}) or {}).items():
                if labels.get(key) != value:
                    problems.append(f"{name}: Service {get(doc, 'metadata.name')} selects {key}={value}, which the pods do not carry")
    return {"kind": kind, "labels": labels}


# ---- Kubernetes: namespace and network -------------------------------------------------------------------------------
def check_namespace(path: Path, docs: list[dict], problems: list[str]) -> None:
    spaces = [d for d in docs if d.get("kind") == "Namespace"]
    if len(spaces) != 1 or get(spaces[0], "metadata.name") != NAMESPACE:
        problems.append(f"{path.name}: expected one Namespace named {NAMESPACE}")
        return
    labels = get(spaces[0], "metadata.labels", {}) or {}
    for label in ("pod-security.kubernetes.io/enforce", "pod-security.kubernetes.io/warn"):
        if labels.get(label) != "restricted":
            problems.append(f"{path.name}: {label} must be restricted")


def check_network(path: Path, docs: list[dict], workload_labels: list[dict], problems: list[str]) -> None:
    policies = {get(d, "metadata.name"): d for d in docs if d.get("kind") == "NetworkPolicy"}
    for policy in policies.values():
        if get(policy, "metadata.namespace") != NAMESPACE:
            problems.append(f"{path.name}: NetworkPolicy {get(policy, 'metadata.name')} is not in {NAMESPACE}; a policy that selects the "
                            "brokers cuts off every source it does not list, so none is shipped for the orchestration namespace")
    deny = policies.get("default-deny-all")
    if not deny or get(deny, "spec.podSelector") != {} or set(get(deny, "spec.policyTypes", []) or []) != {"Ingress", "Egress"}:
        problems.append(f"{path.name}: default-deny-all must select every pod and deny Ingress and Egress")
    egress = policies.get("order-workers-egress")
    if not egress:
        problems.append(f"{path.name}: order-workers-egress is missing")
        return
    wanted = get(egress, "spec.podSelector.matchLabels", {}) or {}
    for labels in workload_labels:
        if any(labels.get(k) != v for k, v in wanted.items()) or not wanted:
            problems.append(f"{path.name}: order-workers-egress does not select the workload pods")
    seen: set[int] = set()
    for rule in get(egress, "spec.egress", []) or []:
        for port in rule.get("ports") or []:
            seen.add(int(port["port"]))
        for target in rule.get("to") or []:
            block = target.get("ipBlock")
            if block and block.get("cidr") == "0.0.0.0/0" and not PRIVATE_RANGES <= set(block.get("except") or []):
                problems.append(f"{path.name}: the rule for 0.0.0.0/0 must except {sorted(PRIVATE_RANGES)}")
    if not seen <= WORKER_EGRESS_PORTS:
        problems.append(f"{path.name}: egress ports {sorted(seen - WORKER_EGRESS_PORTS)} are outside {sorted(WORKER_EGRESS_PORTS)}")
    if not {8080, 26500} <= seen:
        problems.append(f"{path.name}: the workers must reach the Orchestration Cluster on 8080 and 26500")


# ---- Helm values ------------------------------------------------------------------------------------------------------
def _walk(node: Any, trail: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, f"{trail}.{key}" if trail else str(key))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, f"{trail}[{i}]")
    else:
        yield trail, node


def check_values(path: Path, problems: list[str]) -> None:
    values = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    n = path.name
    if get(values, "global.topology.mode") != "orchestration":
        problems.append(f"{n}: global.topology.mode must be orchestration (the split topology)")
    if get(values, "orchestration.enabled") is not True:
        problems.append(f"{n}: orchestration.enabled must be true")
    for key in ("identity.enabled", "optimize.enabled"):
        if get(values, key) is not False:
            problems.append(f"{n}: {key} must be false in the orchestration release; Management Identity and Optimize have their own releases")
    if get(values, "global.identity.auth.enabled") is not True:
        problems.append(f"{n}: global.identity.auth.enabled must be true")
    if not get(values, "global.identity.service.url"):
        problems.append(f"{n}: global.identity.service.url must point at the Management Identity of the Hub release")
    sizes = {}
    for key in ("clusterSize", "partitionCount", "replicationFactor"):
        try:
            sizes[key] = int(get(values, f"orchestration.{key}"))
        except (TypeError, ValueError):
            problems.append(f"{n}: orchestration.{key} must be a whole number")
    if len(sizes) == 3:
        if sizes["partitionCount"] < 1:
            problems.append(f"{n}: partitionCount must be at least 1")
        if sizes["replicationFactor"] % 2 == 0:
            problems.append(f"{n}: replicationFactor {sizes['replicationFactor']} is even; the docs recommend an odd one")
        if sizes["replicationFactor"] > sizes["clusterSize"]:
            problems.append(f"{n}: replicationFactor cannot be larger than clusterSize")
    resources = get(values, "orchestration.resources", {}) or {}
    for kind in ("requests", "limits"):
        for resource in ("cpu", "memory"):
            if not get(resources, f"{kind}.{resource}"):
                problems.append(f"{n}: orchestration.resources.{kind}.{resource} is not set")
    if memory_bytes(get(resources, "requests.memory")) != memory_bytes(get(resources, "limits.memory")):
        problems.append(f"{n}: the broker memory request must equal its limit")
    if get(values, "orchestration.serviceAccount.enabled") is not False:
        problems.append(f"{n}: orchestration.serviceAccount.enabled must be false, the broker does not use the Kubernetes API")
    budget = get(values, "orchestration.podDisruptionBudget", {}) or {}
    if budget.get("enabled") is not True:
        problems.append(f"{n}: orchestration.podDisruptionBudget.enabled must be true")
    elif not isinstance(budget.get("maxUnavailable"), int) or budget["maxUnavailable"] < 1 or (
            sizes.get("replicationFactor") and budget["maxUnavailable"] > (sizes["replicationFactor"] - 1) // 2):
        problems.append(f"{n}: podDisruptionBudget.maxUnavailable must be at least 1 and keep a quorum of the replication factor")
    constraints = get(values, "orchestration.topologySpreadConstraints") or []
    if not constraints:
        problems.append(f"{n}: orchestration.topologySpreadConstraints is empty")
    for c in constraints:
        if c.get("whenUnsatisfiable") != "ScheduleAnyway":
            problems.append(f"{n}: topologySpreadConstraints must use ScheduleAnyway; DoNotSchedule can leave brokers Pending")
    if get(values, "orchestration.data.secondaryStorage.type") not in ("elasticsearch", "opensearch"):
        problems.append(f"{n}: orchestration.data.secondaryStorage.type must be elasticsearch or opensearch")
    if get(values, "orchestration.ingress.grpc.enabled") is not False:
        problems.append(f"{n}: orchestration.ingress.grpc.enabled must be false while every client runs inside the cluster")
    for trail, value in _walk(values):
        key = trail.rsplit(".", 1)[-1]
        if key.lower() in ("password", "secret", "clientsecret", "token", "apikey") and isinstance(value, (str, int)) and value != "":
            problems.append(f"{n}: {trail} holds a literal value; use existingSecret")
        if isinstance(value, str) and value.startswith("http://") and not is_cluster_host(host_of(value)):
            problems.append(f"{n}: {trail} is plain http to a host outside the cluster")
    secrets = [t for t, _ in _walk(values) if t.endswith(".secret.existingSecret")]
    if not secrets:
        problems.append(f"{n}: no credential comes from an existingSecret")
    extra = get(values, "orchestration.extraConfiguration") or []
    config: dict = {}
    for item in extra:
        try:
            config = yaml.safe_load(item.get("content", "")) or {}
        except yaml.YAMLError:
            problems.append(f"{n}: extraConfiguration {item.get('file')} is not valid YAML")
    storage = get(config, "camunda.data.secondary-storage", {}) or {}
    if get(storage, "retention.enabled") is not True or not get(storage, "retention.minimum-age"):
        problems.append(f"{n}: secondary storage retention must be enabled with a minimum-age")
    replicas = get(storage, "elasticsearch.number-of-replicas")
    if not isinstance(replicas, int) or replicas < 1:
        problems.append(f"{n}: the index replica count (number-of-replicas) must be at least 1 in a multi-node setup")
    if get(values, "prometheusServiceMonitor.enabled") is not True:
        problems.append(f"{n}: prometheusServiceMonitor.enabled must be true, day 28 scrapes the brokers")


# ---- Compose ----------------------------------------------------------------------------------------------------------
def check_compose(path: Path, env_example: Path | None, problems: list[str]) -> int:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    n = path.name
    services = data.get("services") or {}
    if set(services) != {"order-app", "order-worker"}:
        problems.append(f"{n}: expected the services order-app and order-worker, found {sorted(services)}")
    profiles = [tuple(s.get("profiles") or []) for s in services.values()]
    if sorted(profiles) != [("java",), ("python",)]:
        problems.append(f"{n}: each service needs exactly one profile, python or java, so that only one runs")
    top_secrets = data.get("secrets") or {}
    for name, svc in services.items():
        where = f"{n} {name}"
        image = str(svc.get("image", ""))
        if not re.fullmatch(r"\$\{[A-Z_]+:\?[^}]+\}", image):
            problems.append(f"{where}: image must be a required variable (${{NAME:?message}}), never a literal or a default")
        if svc.get("read_only") is not True:
            problems.append(f"{where}: read_only must be true")
        user = str(svc.get("user", ""))
        if not re.fullmatch(r"[1-9]\d*(:[1-9]\d*)?", user):
            problems.append(f"{where}: user must be a non-root uid:gid")
        if "ALL" not in (svc.get("cap_drop") or []) or svc.get("cap_add"):
            problems.append(f"{where}: cap_drop must be ALL and cap_add empty")
        if "no-new-privileges:true" not in (svc.get("security_opt") or []):
            problems.append(f"{where}: security_opt needs no-new-privileges:true")
        if svc.get("privileged") or svc.get("network_mode") == "host" or svc.get("pid") == "host":
            problems.append(f"{where}: privileged, host network and host pid are not allowed")
        if svc.get("ports"):
            problems.append(f"{where}: no ports are published, the application opens none")
        for limit in ("mem_limit", "cpus", "pids_limit"):
            if not svc.get(limit):
                problems.append(f"{where}: {limit} is not set")
        if not svc.get("restart"):
            problems.append(f"{where}: restart is not set")
        options = get(svc, "logging.options", {}) or {}
        if not options.get("max-size") or not options.get("max-file"):
            problems.append(f"{where}: logging needs max-size and max-file, or the disk fills")
        environment = svc.get("environment") or {}
        if isinstance(environment, list):
            environment = dict(item.split("=", 1) for item in environment)
        _check_secret_settings(f"{where} environment", environment, problems)
        if any(str(v).startswith("http://") and not is_cluster_host(host_of(str(v))) and "${" not in str(v) for v in environment.values()):
            problems.append(f"{where}: a literal plain-http address outside the cluster")
        drain = environment.get("ORDER_APP_DRAIN_SECONDS")
        grace = seconds(svc.get("stop_grace_period", "10s"))
        if grace is None or grace < MIN_GRACE_SECONDS or (drain is not None and grace <= float(drain)):
            problems.append(f"{where}: stop_grace_period must be at least {MIN_GRACE_SECONDS}s and longer than ORDER_APP_DRAIN_SECONDS")
        for volume in svc.get("volumes") or []:
            source = str(volume).split(":", 1)[0]
            if source.startswith(("/", ".", "~")):
                problems.append(f"{where}: bind mount {volume} is not allowed; use a named volume")
        for secret in svc.get("secrets") or []:
            ref = secret["source"] if isinstance(secret, dict) else secret
            if ref not in top_secrets:
                problems.append(f"{where}: secret {ref} is not declared")
    for name, spec in top_secrets.items():
        if "file" not in spec or "environment" in spec:
            problems.append(f"{n}: secret {name} must come from a file")
        elif not str(spec["file"]).startswith("./secrets/"):
            problems.append(f"{n}: secret {name} must live under ./secrets/, which git ignores")
    guard = path.parent / "secrets" / ".gitignore"
    if not guard.exists() or "*" not in guard.read_text(encoding="utf-8").split():
        problems.append(f"{n}: deploy/compose/secrets/.gitignore must ignore everything")
    if (data.get("networks") or {}).get("default", {}).get("external") is not True:
        problems.append(f"{n}: the default network must be the external Camunda network")
    if env_example is not None:
        for line in env_example.read_text(encoding="utf-8").splitlines():
            found = re.match(r"^\s*#?\s*([A-Z0-9_]+)=(.*)$", line)
            if found and SECRET_NAME.search(found.group(1)) and not found.group(1).endswith("_FILE") and found.group(2).strip():
                problems.append(f"{env_example.name}: {found.group(1)} has a value")
        wanted = set(re.findall(r"\$\{([A-Z_]+):\?", path.read_text(encoding="utf-8")))
        have = {m.group(1) for m in re.finditer(r"^\s*#?\s*([A-Z0-9_]+)=", env_example.read_text(encoding="utf-8"), re.M)}
        if wanted - have:
            problems.append(f"{env_example.name}: does not list {sorted(wanted - have)}, which {n} requires")
    return len(services)


# ---- the schema check, and everything together ----------------------------------------------------------------------
def check_schema(files: list[Path], version: str | None, require: bool, problems: list[str]) -> int:
    if kubernetes_validate is None:
        if require:
            problems.append("kubernetes-validate is not installed, so no manifest was checked against the schema (pip install kubernetes-validate)")
        else:
            print("warning: kubernetes-validate is not installed, so no manifest was checked against the schema")
        return 0
    version = version or kubernetes_validate.latest_version()
    known = {kubernetes_validate.utils.major_minor(v) for v in kubernetes_validate.utils.all_versions()}
    if kubernetes_validate.utils.major_minor(version.lstrip("v")) not in known:
        problems.append(f"kubernetes-validate has no schema for version {version}; it knows {min(known)} to {max(known)}")
        return 0
    count = 0
    for path in files:
        for doc in load_docs(path):
            count += 1
            try:
                kubernetes_validate.validate(doc, version, strict=True)
            except kubernetes_validate.ValidationError as error:
                problems.append(f"{path.name}: {doc.get('kind')}/{get(doc, 'metadata.name')} fails the {version} schema: {error.message}")
            except (kubernetes_validate.SchemaNotFoundError, kubernetes_validate.InvalidSchemaError) as error:
                problems.append(f"{path.name}: no schema for {doc.get('kind')} in {version}: {error}")
    return count


def validate(deploy: Path, require_schema: bool = False, version: str | None = None) -> tuple[list[str], dict[str, int]]:
    problems: list[str] = []
    services = deploy / "kubernetes" / "order-services"
    common = sorted((services / "common").glob("*.yaml"))
    namespace = [p for p in common if p.name == "namespace.yaml"]
    network = [p for p in common if p.name == "networkpolicy.yaml"]
    if not namespace or not network:
        problems.append("common/namespace.yaml and common/networkpolicy.yaml are required")
    for path in namespace:
        check_namespace(path, load_docs(path), problems)
    workload_files = sorted(p for impl in ("python", "java") for p in (services / impl).glob("*.yaml"))
    if len(workload_files) != 2:
        problems.append(f"expected one workload file for python and one for java, found {len(workload_files)}")
    labels = []
    for path in workload_files:
        info = check_workload(path, load_docs(path), problems)
        if info:
            labels.append(info["labels"])
    for path in network:
        check_network(path, load_docs(path), labels, problems)
    values = deploy / "kubernetes" / "camunda" / "orchestration-values.yaml"
    if values.exists():
        check_values(values, problems)
    else:
        problems.append("deploy/kubernetes/camunda/orchestration-values.yaml is missing")
    compose = deploy / "compose" / "compose.yaml"
    compose_services = 0
    if compose.exists():
        example = deploy / "compose" / ".env.example"
        compose_services = check_compose(compose, example if example.exists() else None, problems)
    else:
        problems.append("deploy/compose/compose.yaml is missing")
    kube_files = namespace + network + workload_files
    objects = sum(len(load_docs(p)) for p in kube_files)
    checked = check_schema(kube_files, version, require_schema, problems)
    counts = {"kubernetes objects": objects, "workloads": len(workload_files), "compose services": compose_services,
              "values files": int(values.exists()), "placeholders to replace": placeholders(deploy)}
    if checked:
        counts["objects against the schema"] = checked
    return problems, counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--deploy", type=Path, default=Path("deploy"), help="the deploy folder")
    parser.add_argument("--require-schema", action="store_true", help="fail when kubernetes-validate is not installed")
    parser.add_argument("--kubernetes-version", help="schema version for kubernetes-validate (default: its newest)")
    args = parser.parse_args(argv)
    problems, counts = validate(args.deploy, args.require_schema, args.kubernetes_version)
    for problem in problems:
        print(f"error: {problem}")
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print("ok: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
