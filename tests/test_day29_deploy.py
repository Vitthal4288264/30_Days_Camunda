"""Day 29: the deployment files (Kubernetes manifests, Helm values, Compose file) and the checker that holds them together.

Nothing here applies a manifest, renders a chart or starts a container. The checker reads YAML; every rule is shown to have teeth:
a good copy of the files is broken in one place and the matching message must appear.

This file is copied unchanged into Day-29/tests. It finds the deploy folder relative to its own folder: the repository root
and Day-29 both hold `deploy/` next to `tests/`.
"""

import copy
import shutil
from pathlib import Path

import pytest
import yaml

import validate_deploy as vd

HERE = Path(__file__).resolve().parent.parent
DEPLOY = HERE / "deploy"
SERVICES = Path("kubernetes/order-services")
PY = SERVICES / "python/order-app.yaml"
JAVA = SERVICES / "java/order-worker.yaml"
NS = SERVICES / "common/namespace.yaml"
NET = SERVICES / "common/networkpolicy.yaml"
VALUES = Path("kubernetes/camunda/orchestration-values.yaml")
COMPOSE = Path("compose/compose.yaml")
ENV = Path("compose/.env.example")


@pytest.fixture
def tree(tmp_path):
    """A private copy of deploy/ that a test may break."""
    target = tmp_path / "deploy"
    shutil.copytree(DEPLOY, target)
    return target


def edit_docs(tree: Path, name: Path, change) -> None:
    """Load every document of a file, let `change(docs)` break one, write the file back."""
    path = tree / name
    docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    change(docs)
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False), encoding="utf-8")


def edit_one(tree: Path, name: Path, change) -> None:
    path = tree / name
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def kind(docs, wanted):
    return next(d for d in docs if d["kind"] == wanted)


def pod(docs):
    return kind(docs, next(k for k in ("StatefulSet", "Deployment") if any(d["kind"] == k for d in docs)))["spec"]["template"]["spec"]


def container(docs):
    return pod(docs)["containers"][0]


def problems_of(tree, **kw):
    problems, _ = vd.validate(tree, **kw)
    return problems


def assert_reported(tree, expected):
    problems = problems_of(tree)
    assert any(expected in p for p in problems), (expected, problems)


# ---- the shipped files are good ---------------------------------------------------------------------------------------
def test_the_shipped_deployment_files_pass_the_checker():
    problems, counts = vd.validate(DEPLOY)
    assert problems == []
    assert counts["kubernetes objects"] == 8 and counts["workloads"] == 2 and counts["compose services"] == 2
    assert counts["values files"] == 1 and counts["placeholders to replace"] == 20


def test_the_command_line_says_ok_and_exits_zero(capsys):
    assert vd.main(["--deploy", str(DEPLOY)]) == 0
    assert capsys.readouterr().out.startswith("ok: 8 kubernetes objects, 2 workloads, 2 compose services, 1 values files")


def test_the_command_line_fails_and_lists_each_problem(tree, capsys):
    edit_docs(tree, PY, lambda docs: container(docs).update(image="registry.example.com/camunda30/order-app:latest"))
    assert vd.main(["--deploy", str(tree)]) == 1
    out = capsys.readouterr().out
    assert "error: order-app.yaml" in out and "latest" in out and "1 problem(s)" in out


def test_a_missing_file_is_reported_not_raised(tree):
    (tree / VALUES).unlink()
    (tree / COMPOSE).unlink()
    problems = problems_of(tree)
    assert any("orchestration-values.yaml is missing" in p for p in problems)
    assert any("compose.yaml is missing" in p for p in problems)


# ---- Kubernetes workloads: each mutation of the good file is reported -------------------------------------------------
def _container(**changes):
    def apply(docs):
        container(docs).update(changes)
    return apply


def _security(**changes):
    def apply(docs):
        container(docs)["securityContext"].update(changes)
    return apply


def _spec(**changes):
    def apply(docs):
        pod(docs).update(changes)
    return apply


def _drop(path):
    def apply(docs):
        node = container(docs)
        *parents, last = path.split(".")
        for step in parents:
            node = node[step]
        del node[last]
    return apply


def _config(**changes):
    def apply(docs):
        kind(docs, "ConfigMap")["data"].update(changes)
    return apply


def _add_doc(doc):
    return lambda docs: docs.append(doc)


WORKLOAD_MUTATIONS = [
    ("image on latest", _container(image="registry.example.com/camunda30/order-app:latest"), "uses latest"),
    ("image without tag", _container(image="registry.example.com/camunda30/order-app"), "no tag or digest"),
    ("privilege escalation", _security(allowPrivilegeEscalation=True), "allowPrivilegeEscalation must be false"),
    ("writable root", _security(readOnlyRootFilesystem=False), "readOnlyRootFilesystem must be true"),
    ("privileged", _security(privileged=True), "privileged container"),
    ("runs as root", _security(runAsUser=0), "runAsUser must be a non-zero number"),
    ("may run as root", _security(runAsNonRoot=False), "runAsNonRoot must be true"),
    ("capabilities kept", _security(capabilities={"drop": ["NET_RAW"]}), "capabilities.drop must contain ALL"),
    ("capability added", _security(capabilities={"drop": ["ALL"], "add": ["SYS_ADMIN"]}), "may not be added back"),
    ("no seccomp", lambda docs: (_drop("securityContext.seccompProfile")(docs), pod(docs)["securityContext"].pop("seccompProfile")),
     "seccompProfile must be RuntimeDefault or Localhost"),
    ("no memory limit", _drop("resources.limits.memory"), "resources.limits.memory is not set"),
    ("no cpu request", _drop("resources.requests.cpu"), "resources.requests.cpu is not set"),
    ("memory request below limit", lambda docs: container(docs)["resources"]["requests"].update(memory="128Mi"),
     "memory request must equal the memory limit"),
    ("service account token", _spec(automountServiceAccountToken=True), "automountServiceAccountToken must be false"),
    ("host network", _spec(hostNetwork=True), "hostNetwork is not allowed"),
    ("host path volume", lambda docs: pod(docs)["volumes"].append({"name": "host", "hostPath": {"path": "/var"}}),
     "not allowed by the restricted profile"),
    ("emptyDir without limit", lambda docs: pod(docs)["volumes"].append({"name": "scratch", "emptyDir": {}}), "has no sizeLimit"),
    ("mount without volume", lambda docs: container(docs)["volumeMounts"].append({"name": "ghost", "mountPath": "/ghost"}),
     "mount ghost has no volume"),
    ("host port", _container(ports=[{"containerPort": 80, "hostPort": 80}]), "hostPort is not allowed"),
    ("no grace period", lambda docs: pod(docs).pop("terminationGracePeriodSeconds"), "terminationGracePeriodSeconds must be set"),
    ("secret in the ConfigMap", _config(PAYMENT_API_TOKEN="abc123"), "PAYMENT_API_TOKEN holds a literal value"),
    ("client secret in the ConfigMap", _config(CAMUNDA_CLIENT_SECRET="abc123"), "CAMUNDA_CLIENT_SECRET holds a literal value"),
    ("secret file outside /run/secrets", _config(PAYMENT_API_TOKEN_FILE="/etc/token"), "must point under /run/secrets/"),
    ("secret literal in env", _container(env=[{"name": "PAYMENT_API_TOKEN", "value": "abc123"}]), "PAYMENT_API_TOKEN holds a literal value"),
    ("stock outside a volume", _config(INVENTORY_DB="/tmp/stock.db"), "is not on a volume that survives a restart"),
    ("plain http outside the cluster", _config(CAMUNDA_REST_ADDRESS="http://gateway.example.com:8080"), "outside the cluster"),
    ("plain http without the flag", _config(CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS="false"), "refuses credentials over http"),
    ("flag without plain http", _config(CAMUNDA_REST_ADDRESS="https://gateway.example.com:8080"), "no address needs it"),
    ("a Secret object", _add_doc({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "s", "namespace": "order-services"},
                                  "data": {"k": "dg=="}}), "must not be committed"),
    ("other namespace", lambda docs: kind(docs, "StatefulSet")["metadata"].update(namespace="default"), "namespace must be order-services"),
    ("part-of label missing", lambda docs: kind(docs, "StatefulSet")["spec"]["template"]["metadata"]["labels"].pop("app.kubernetes.io/part-of"),
     "network policy selects on it"),
    ("service selects other pods", lambda docs: kind(docs, "Service")["spec"]["selector"].update({"app.kubernetes.io/name": "other"}),
     "which the pods do not carry"),
    ("two replicas", lambda docs: kind(docs, "StatefulSet")["spec"].update(replicas=2), "replicas must be 1"),
    ("settings not read", lambda docs: container(docs).pop("envFrom"), "does not read its settings from the ConfigMap"),
]


@pytest.mark.parametrize(("label", "change", "expected"), WORKLOAD_MUTATIONS, ids=[m[0] for m in WORKLOAD_MUTATIONS])
def test_a_broken_python_workload_is_reported(tree, label, change, expected):
    edit_docs(tree, PY, change)
    assert_reported(tree, expected)


def test_a_grace_period_not_longer_than_the_drain_is_reported(tree):
    edit_docs(tree, PY, lambda docs: (_config(ORDER_APP_DRAIN_SECONDS="40")(docs)))
    assert_reported(tree, "must be larger than ORDER_APP_DRAIN_SECONDS (40)")


def test_a_grace_period_that_is_too_short_is_reported(tree):
    edit_docs(tree, PY, _spec(terminationGracePeriodSeconds=10))
    assert_reported(tree, "terminationGracePeriodSeconds must be set to at least 30")


def test_a_statefulset_that_does_not_roll_one_pod_at_a_time_is_reported(tree):
    edit_docs(tree, PY, lambda docs: kind(docs, "StatefulSet")["spec"].update(updateStrategy={"type": "OnDelete"}))
    assert_reported(tree, "must roll one pod at a time")


def test_a_java_deployment_must_stop_the_old_pod_first(tree):
    edit_docs(tree, JAVA, lambda docs: kind(docs, "Deployment")["spec"].update(strategy={"type": "RollingUpdate"}))
    assert_reported(tree, "must use strategy Recreate")


def test_two_java_replicas_are_reported(tree):
    edit_docs(tree, JAVA, lambda docs: kind(docs, "Deployment")["spec"].update(replicas=3))
    assert_reported(tree, "replicas must be 1")


def test_the_java_client_secret_may_only_come_from_a_secret(tree):
    def literal(docs):
        container(docs)["env"][0] = {"name": "CAMUNDA_CLIENT_AUTH_CLIENTSECRET", "value": "abc123"}
    edit_docs(tree, JAVA, literal)
    assert_reported(tree, "CAMUNDA_CLIENT_AUTH_CLIENTSECRET holds a literal value")


def test_two_workload_files_are_required(tree):
    (tree / JAVA).unlink()
    assert_reported(tree, "expected one workload file for python and one for java")


def test_a_file_with_two_workloads_is_reported(tree):
    edit_docs(tree, JAVA, lambda docs: docs.append(copy.deepcopy(kind(docs, "Deployment"))))
    assert_reported(tree, "expected exactly one Deployment or StatefulSet, found 2")


# ---- namespace and network policy -------------------------------------------------------------------------------------
def test_a_namespace_without_the_restricted_label_is_reported(tree):
    edit_docs(tree, NS, lambda docs: docs[0]["metadata"]["labels"].update({"pod-security.kubernetes.io/enforce": "baseline"}))
    assert_reported(tree, "pod-security.kubernetes.io/enforce must be restricted")


def test_a_namespace_with_another_name_is_reported(tree):
    edit_docs(tree, NS, lambda docs: docs[0]["metadata"].update(name="orders"))
    assert_reported(tree, "expected one Namespace named order-services")


NETWORK_MUTATIONS = [
    ("no default deny", lambda docs: docs.pop(0), "default-deny-all must select every pod"),
    ("deny without egress", lambda docs: docs[0]["spec"].update(policyTypes=["Ingress"]), "default-deny-all must select every pod"),
    ("worker policy gone", lambda docs: docs.pop(1), "order-workers-egress is missing"),
    ("database port opened", lambda docs: docs[1]["spec"]["egress"][1]["ports"].append({"protocol": "TCP", "port": 5432}),
     "egress ports [5432] are outside"),
    ("no broker ports", lambda docs: docs[1]["spec"]["egress"][1].update(ports=[{"protocol": "TCP", "port": 8080}]),
     "must reach the Orchestration Cluster on 8080 and 26500"),
    ("internet rule without exceptions", lambda docs: docs[1]["spec"]["egress"][2]["to"][0]["ipBlock"].pop("except"),
     "must except"),
    ("policy for the orchestration namespace", lambda docs: docs[1]["metadata"].update(namespace="orchestration"), "is not in order-services"),
    ("policy selects other pods", lambda docs: docs[1]["spec"].update(podSelector={"matchLabels": {"app": "x"}}),
     "does not select the workload pods"),
]


@pytest.mark.parametrize(("label", "change", "expected"), NETWORK_MUTATIONS, ids=[m[0] for m in NETWORK_MUTATIONS])
def test_a_broken_network_policy_is_reported(tree, label, change, expected):
    edit_docs(tree, NET, change)
    assert_reported(tree, expected)


# ---- Helm values --------------------------------------------------------------------------------------------------------
def _set(path, value):
    def apply(data):
        *parents, last = path.split(".")
        node = data
        for step in parents:
            node = node.setdefault(step, {})
        node[last] = value
    return apply


def _unset(path):
    def apply(data):
        *parents, last = path.split(".")
        node = data
        for step in parents:
            node = node[step]
        del node[last]
    return apply


def _extra(**changes):
    def apply(data):
        item = data["orchestration"]["extraConfiguration"][0]
        config = yaml.safe_load(item["content"])
        storage = config["camunda"]["data"]["secondary-storage"]
        for dotted, value in changes.items():
            node = storage
            *parents, last = dotted.split("/")
            for step in parents:
                node = node[step]
            node[last] = value
        item["content"] = yaml.safe_dump(config)
    return apply


VALUES_MUTATIONS = [
    ("not the split topology", _set("global.topology.mode", "combined"), "topology.mode must be orchestration"),
    ("orchestration off", _set("orchestration.enabled", False), "orchestration.enabled must be true"),
    ("identity on", _set("identity.enabled", True), "identity.enabled must be false"),
    ("optimize on", _set("optimize.enabled", True), "optimize.enabled must be false"),
    ("identity auth off", _set("global.identity.auth.enabled", False), "global.identity.auth.enabled must be true"),
    ("no identity url", _set("global.identity.service.url", ""), "global.identity.service.url must point"),
    ("even replication factor", _set("orchestration.replicationFactor", "2"), "is even"),
    ("factor above the cluster", _set("orchestration.replicationFactor", "5"), "cannot be larger than clusterSize"),
    ("cluster size not a number", _set("orchestration.clusterSize", "three"), "clusterSize must be a whole number"),
    ("no partitions", _set("orchestration.partitionCount", "0"), "partitionCount must be at least 1"),
    ("no cpu limit", _unset("orchestration.resources.limits.cpu"), "resources.limits.cpu is not set"),
    ("memory request below limit", _set("orchestration.resources.requests.memory", "2Gi"), "memory request must equal its limit"),
    ("service account on", _set("orchestration.serviceAccount.enabled", True), "serviceAccount.enabled must be false"),
    ("no disruption budget", _set("orchestration.podDisruptionBudget.enabled", False), "podDisruptionBudget.enabled must be true"),
    ("budget allows losing quorum", _set("orchestration.podDisruptionBudget.maxUnavailable", 2), "keep a quorum"),
    ("hard spread", lambda d: d["orchestration"]["topologySpreadConstraints"][0].update(whenUnsatisfiable="DoNotSchedule"), "ScheduleAnyway"),
    ("no spread", _set("orchestration.topologySpreadConstraints", []), "topologySpreadConstraints is empty"),
    ("no secondary storage type", _unset("orchestration.data.secondaryStorage.type"), "secondaryStorage.type must be"),
    ("grpc ingress on", _set("orchestration.ingress.grpc.enabled", True), "ingress.grpc.enabled must be false"),
    ("inline password", _set("orchestration.data.secondaryStorage.elasticsearch.auth.password", "hunter2"), "holds a literal value"),
    ("secret as a plain string", _set("orchestration.security.authentication.oidc.secret", "plain"), "holds a literal value"),
    ("plain http issuer", _set("global.identity.auth.issuer", "http://login.example.com/realms/x"), "plain http to a host outside"),
    ("no existing secret", lambda d: d["orchestration"]["data"]["secondaryStorage"]["elasticsearch"].update(auth={"username": "u"}) or
     d["orchestration"]["security"]["authentication"]["oidc"].pop("secret"), "no credential comes from an existingSecret"),
    ("retention off", _extra(**{"retention/enabled": False}), "retention must be enabled"),
    ("no index replicas", _extra(**{"elasticsearch/number-of-replicas": 0}), "number-of-replicas"),
    ("service monitor off", _set("prometheusServiceMonitor.enabled", False), "prometheusServiceMonitor.enabled must be true"),
]


@pytest.mark.parametrize(("label", "change", "expected"), VALUES_MUTATIONS, ids=[m[0] for m in VALUES_MUTATIONS])
def test_broken_helm_values_are_reported(tree, label, change, expected):
    edit_one(tree, VALUES, change)
    assert_reported(tree, expected)


def test_extra_configuration_that_is_not_yaml_is_reported(tree):
    edit_one(tree, VALUES, lambda d: d["orchestration"]["extraConfiguration"][0].update(content="a: [unclosed"))
    assert_reported(tree, "is not valid YAML")


# ---- Compose --------------------------------------------------------------------------------------------------------------
def _svc(name, **changes):
    def apply(data):
        data["services"][name].update(changes)
    return apply


def _svc_drop(name, key):
    def apply(data):
        data["services"][name].pop(key)
    return apply


COMPOSE_MUTATIONS = [
    ("literal image", _svc("order-app", image="registry.example.com/camunda30/order-app:1.0"), "image must be a required variable"),
    ("image with a default", _svc("order-app", image="${ORDER_APP_IMAGE:-order-app:latest}"), "image must be a required variable"),
    ("writable root", _svc("order-app", read_only=False), "read_only must be true"),
    ("root user", _svc("order-app", user="0:0"), "user must be a non-root uid:gid"),
    ("no user", _svc_drop("order-app", "user"), "user must be a non-root uid:gid"),
    ("capability added", _svc("order-app", cap_add=["SYS_ADMIN"]), "cap_drop must be ALL and cap_add empty"),
    ("no new privileges missing", _svc("order-app", security_opt=[]), "no-new-privileges:true"),
    ("privileged", _svc("order-app", privileged=True), "privileged, host network"),
    ("host network", _svc("order-worker", network_mode="host"), "privileged, host network"),
    ("published port", _svc("order-app", ports=["8080:8080"]), "no ports are published"),
    ("no memory limit", _svc_drop("order-app", "mem_limit"), "mem_limit is not set"),
    ("no pids limit", _svc_drop("order-worker", "pids_limit"), "pids_limit is not set"),
    ("no restart policy", _svc_drop("order-app", "restart"), "restart is not set"),
    ("unbounded logs", _svc("order-app", logging={"driver": "json-file"}), "logging needs max-size and max-file"),
    ("secret in the environment", lambda d: d["services"]["order-app"]["environment"].update(PAYMENT_API_TOKEN="abc123"),
     "PAYMENT_API_TOKEN holds a literal value"),
    ("secret file outside /run/secrets", lambda d: d["services"]["order-app"]["environment"].update(PAYMENT_API_TOKEN_FILE="/etc/t"),
     "must point under /run/secrets/"),
    ("plain http address", lambda d: d["services"]["order-app"]["environment"].update(PAYMENT_API_BASE_URL="http://pay.example.com"),
     "plain-http address outside the cluster"),
    ("short grace period", _svc("order-app", stop_grace_period="10s"), "stop_grace_period must be at least 30s"),
    ("grace period below the drain", lambda d: d["services"]["order-app"]["environment"].update(ORDER_APP_DRAIN_SECONDS="45"),
     "longer than ORDER_APP_DRAIN_SECONDS"),
    ("bind mount", _svc("order-app", volumes=["./stock:/data"]), "bind mount ./stock:/data is not allowed"),
    ("both services in one profile", _svc("order-worker", profiles=["python"]), "exactly one profile"),
    ("undeclared secret", _svc("order-app", secrets=["ghost"]), "secret ghost is not declared"),
    ("secret from the environment", lambda d: d["secrets"].update(camunda_client_secret={"environment": "SECRET"}),
     "must come from a file"),
    ("secret file elsewhere", lambda d: d["secrets"].update(camunda_client_secret={"file": "/etc/camunda/secret"}),
     "must live under ./secrets/"),
    ("network not external", lambda d: d["networks"]["default"].update(external=False), "external Camunda network"),
    ("extra service", lambda d: d["services"].update(extra={"image": "x"}), "expected the services order-app and order-worker"),
]


@pytest.mark.parametrize(("label", "change", "expected"), COMPOSE_MUTATIONS, ids=[m[0] for m in COMPOSE_MUTATIONS])
def test_a_broken_compose_file_is_reported(tree, label, change, expected):
    edit_one(tree, COMPOSE, change)
    assert_reported(tree, expected)


def test_a_secrets_folder_that_git_does_not_ignore_is_reported(tree):
    (tree / "compose/secrets/.gitignore").write_text("*.tmp\n", encoding="utf-8")
    assert_reported(tree, "secrets/.gitignore must ignore everything")


def test_an_env_example_with_a_secret_value_is_reported(tree):
    path = tree / ENV
    path.write_text(path.read_text(encoding="utf-8") + "PAYMENT_API_TOKEN=abc123\n", encoding="utf-8")
    assert_reported(tree, "PAYMENT_API_TOKEN has a value")


def test_an_env_example_that_misses_a_required_variable_is_reported(tree):
    path = tree / ENV
    path.write_text(path.read_text(encoding="utf-8").replace("CAMUNDA_CLIENT_ID=order-services\n", ""), encoding="utf-8")
    assert_reported(tree, ".env.example: does not list")


# ---- the schema check -------------------------------------------------------------------------------------------------------
needs_schema = pytest.mark.skipif(vd.kubernetes_validate is None, reason="kubernetes-validate is not installed")


@needs_schema
def test_every_object_passes_the_offline_schema_check():
    problems, counts = vd.validate(DEPLOY, require_schema=True)
    assert problems == [] and counts["objects against the schema"] == 8


@needs_schema
def test_an_object_that_breaks_the_schema_is_reported(tree):
    edit_docs(tree, PY, lambda docs: kind(docs, "StatefulSet")["spec"].update(replicas="one"))
    assert any("fails the" in p and "schema" in p for p in problems_of(tree, require_schema=True))


@needs_schema
def test_an_unknown_field_is_reported_because_the_check_is_strict(tree):
    edit_docs(tree, PY, lambda docs: container(docs).update(imagePullPolicyy="Always"))
    assert any("fails the" in p for p in problems_of(tree, require_schema=True))


@needs_schema
def test_an_unknown_kubernetes_version_is_reported(tree):
    problems = problems_of(tree, require_schema=True, version="0.1")
    assert any("has no schema for version 0.1" in p for p in problems)


def test_a_missing_schema_package_fails_only_when_it_is_required(tree, monkeypatch, capsys):
    monkeypatch.setattr(vd, "kubernetes_validate", None)
    assert problems_of(tree) == []
    assert "no manifest was checked against the schema" in capsys.readouterr().out
    assert any("kubernetes-validate is not installed" in p for p in problems_of(tree, require_schema=True))


# ---- the helpers --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("value", "expected"), [("256Mi", 256 * 1024**2), ("1Gi", 1024**3), ("1g", 10**9), ("512M", 512 * 10**6),
                                                  (1048576, 1048576), ("1024Mi", 1024**3), ("lots", None)])
def test_memory_quantities_are_read(value, expected):
    assert vd.memory_bytes(value) == expected


@pytest.mark.parametrize(("value", "expected"), [("30s", 30), ("2m", 120), ("500ms", 0.5), ("1h", 3600), (45, 45), ("soon", None)])
def test_durations_are_read(value, expected):
    assert vd.seconds(value) == expected


def test_one_gibibyte_written_two_ways_is_the_same_limit(tree):
    edit_docs(tree, JAVA, lambda docs: container(docs)["resources"]["requests"].update(memory="1024Mi"))
    assert problems_of(tree) == []


def test_get_follows_a_path_and_gives_the_default_when_a_step_is_missing():
    assert vd.get({"a": {"b": 1}}, "a.b") == 1
    assert vd.get({"a": {"b": 1}}, "a.c", "x") == "x" and vd.get({"a": 1}, "a.b") is None


@pytest.mark.parametrize(("host", "inside"), [("camunda-zeebe-gateway.orchestration.svc.cluster.local", True), ("gateway.svc", True),
                                              ("gateway.example.com", False), ("localhost", False)])
def test_only_cluster_hosts_may_speak_plain_http(host, inside):
    assert vd.is_cluster_host(host) is inside


def test_placeholders_are_counted_where_the_files_still_need_a_value(tmp_path):
    (tmp_path / "a.yaml").write_text("host: x.example.com\nimage: y:REPLACE_WITH_BUILD_TAG\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("example.com\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("URL=https://login.example.com\n", encoding="utf-8")
    assert vd.placeholders(tmp_path) == 3


# ---- the files agree with each other -------------------------------------------------------------------------------------------
def _env_keys(path: Path) -> set[str]:
    return set(next(d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d["kind"] == "ConfigMap")["data"])


def test_compose_and_kubernetes_name_the_same_settings():
    compose = yaml.safe_load((DEPLOY / COMPOSE).read_text(encoding="utf-8"))["services"]
    assert set(compose["order-app"]["environment"]) <= _env_keys(DEPLOY / PY)
    assert set(compose["order-worker"]["environment"]) - {"SPRING_CONFIG_IMPORT"} <= _env_keys(DEPLOY / JAVA)


def test_both_implementations_reach_the_same_gateway_service():
    python = yaml.safe_load_all((DEPLOY / PY).read_text(encoding="utf-8"))
    java = yaml.safe_load_all((DEPLOY / JAVA).read_text(encoding="utf-8"))
    py_config = next(d for d in python if d["kind"] == "ConfigMap")["data"]
    java_config = next(d for d in java if d["kind"] == "ConfigMap")["data"]
    assert py_config["CAMUNDA_REST_ADDRESS"] == java_config["CAMUNDA_CLIENT_RESTADDRESS"]
    assert java_config["CAMUNDA_CLIENT_GRPCADDRESS"].rsplit(":", 1)[0] == py_config["CAMUNDA_REST_ADDRESS"].rsplit(":", 1)[0]
    assert py_config["CAMUNDA_CLIENT_ID"] == java_config["CAMUNDA_CLIENT_AUTH_CLIENTID"] == "order-services"
    assert py_config["CAMUNDA_TOKEN_AUDIENCE"] == java_config["CAMUNDA_CLIENT_AUTH_AUDIENCE"]


def test_the_network_policy_opens_the_ports_the_gateway_address_uses():
    docs = list(yaml.safe_load_all((DEPLOY / NET).read_text(encoding="utf-8")))
    ports = {p["port"] for rule in docs[1]["spec"]["egress"] for p in rule.get("ports", [])}
    config = next(d for d in yaml.safe_load_all((DEPLOY / PY).read_text(encoding="utf-8")) if d["kind"] == "ConfigMap")["data"]
    assert int(config["CAMUNDA_REST_ADDRESS"].rsplit(":", 1)[1]) in ports and 26500 in ports


def test_the_python_stock_volume_is_the_one_the_database_path_names():
    docs = list(yaml.safe_load_all((DEPLOY / PY).read_text(encoding="utf-8")))
    stateful = kind(docs, "StatefulSet")
    mount = next(m for m in stateful["spec"]["template"]["spec"]["containers"][0]["volumeMounts"] if m["name"] == "data")
    assert mount["mountPath"] == "/data" and stateful["spec"]["volumeClaimTemplates"][0]["metadata"]["name"] == "data"
    assert kind(docs, "ConfigMap")["data"]["INVENTORY_DB"] == "/data/stock.db"


def test_the_helm_values_say_they_were_not_run_and_for_which_chart_they_were_written():
    text = (DEPLOY / VALUES).read_text(encoding="utf-8")
    assert "NOT RUN" in text and "helm template" in text and "15.5.1" in text and "8.10.15" in text
    assert "REPLACE" not in text.replace("REPLACE_WITH_BUILD_TAG", "")
