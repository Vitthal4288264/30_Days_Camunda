# Day 29: a production deployment for the order services: Kubernetes, Compose, sizing and CI/CD notes

Snapshot of the day 29 work. This topic is new and independent of the Java and Python projects, so the folder holds only today's files: the `deploy/` folder (Kubernetes manifests for the order services, Helm values for the Orchestration Cluster release, a hardened Compose file), the two tools `validate_deploy.py` and `size_deployment.py`, the tests, and the one model that defines the three job types of the order workers (`day14_order_fulfillment.bpmn`).

Full notes, including what was and was not verified, live once, in [docs/day29_production_deployment.md](../docs/day29_production_deployment.md); this folder holds no second copy of them.

## What was built

- `deploy/kubernetes/order-services/`: the namespace with the `restricted` Pod Security labels, a default-deny network policy with the workers' egress, and either the Python order application as a StatefulSet (`python/order-app.yaml`) or the Java order worker as a Deployment (`java/order-worker.yaml`). One replica each, because the stock lives in the process or on the pod's volume.
- `deploy/kubernetes/camunda/orchestration-values.yaml`: Helm values for the Orchestration Cluster release (3 brokers, 3 partitions, replication factor 3, secrets from existing Secrets, a pod disruption budget, topology spread, secondary-storage retention). Written for the 8.10 chart 15.5.1 (Camunda 8.10.15) of the version matrix page.
- `deploy/compose/`: a hardened Compose file for the order services on one host (profiles `python` and `java`, never both), `.env.example` without secrets, and a git-ignored `secrets/` folder.
- `size_deployment.py`: the sizing formulas of the 8.10 sizing pages as code, applied to the order process; `python size_deployment.py report`. The business inputs are assumptions, not measurements.
- `validate_deploy.py`: checks the three kinds of file against the rules of the notes (restricted Pod Security profile, one replica and no overlapping update, no secret in a plain setting, requests and limits, network ports, odd replication factor, pod disruption budget, hardened Compose service); `--require-schema` adds the offline `kubernetes-validate` schema check.
- `tests/test_day29_deploy.py` and `tests/test_day29_sizing.py`: 173 tests, among them a mutation of every rule of the checker and the worked examples of the sizing pages.

## How to open or run it

- Without a cluster, from inside this folder: `pip install pytest pyyaml kubernetes-validate`, then `python -m pytest -q`, `python validate_deploy.py --require-schema` and `python size_deployment.py report`.
- To expand the Compose file: `cd deploy/compose`, set the variables of `.env.example` (placeholders are enough for this), `docker compose --profile python config`. Only `config` was run.
- To use the manifests: replace the `example.com` hosts and the image tag (`REPLACE_WITH_BUILD_TAG`), create the Secrets named in the comments, then `kubectl apply -f deploy/kubernetes/order-services/common` and one of `python/` or `java/`. **Not run**, and the policy for the orchestration namespace is deliberately not included (see the notes).
- Nothing here was run against a live Camunda cluster. The target is Camunda 8.10.

## What I learned

- The first question of a production design is what state each piece holds: one in-memory stock turned two simple workers into single replicas with a stop-then-start update.
- A network policy comes in pairs; shipping only the half you own, and saying so, is safer than a policy that locks the other namespace out.
- In the sizing example the cluster is not the bottleneck, the payment worker is, and only the inputs (which are mine) decide that.

## Not verified yet

No manifest was applied, no chart rendered, no container started: this machine has no cluster, `helm`, `kubectl` or Docker daemon. The `helm-template` CI job is the first place the values meet the chart. The docs disagree about whether `orchestration.partitionCount` can grow after install, the Helm key for the broker volume size was not found, the Java secret mount through `configtree` was not tried, and the workers have no health endpoint or metrics. Resource sizes, volume sizes and the order figures are starting points and assumptions. The details are in the notes.
