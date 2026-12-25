# Day 29: a production deployment for the order services: Kubernetes, Compose, sizing and CI/CD notes

Until today the repository could build, secure and watch the order services. It had no description of where they run. Today it gets one: where each piece lives, which files deploy it, what the Camunda 8.10 docs say about partitions, backpressure and worker scaling, how many of each the order example needs, and what a pipeline around all of this would do.

Target: docs version 8.10, read on 2026-12-26 (Asia/Kolkata). The Helm chart named below is the newest 8.10 chart on the version matrix page of that day (15.5.1, for Camunda 8.10.15); I did not pick it from memory and I did not install it. **Nothing was applied to a cluster, no chart was rendered, no container was started, and nothing ran against a Camunda cluster.** What was run: a checker of my own over the YAML, an offline schema check, `docker compose config`, and the tests below. The commands that need a cluster are **documented, not executed**.

## What I built

- **`deploy/kubernetes/order-services/`**: a namespace with the `restricted` Pod Security labels, a default-deny network policy with one egress policy for the workers, and **one of** two workloads: the Python order application as a StatefulSet (`python/order-app.yaml`) or the Java order worker as a Deployment (`java/order-worker.yaml`). Each file also holds its ConfigMap.
- **`deploy/kubernetes/camunda/orchestration-values.yaml`**: Helm values for the Orchestration Cluster release (3 brokers, 3 partitions, replication factor 3, secrets from existing Secrets, a pod disruption budget, topology spread, secondary-storage retention).
- **`deploy/compose/`**: a hardened Compose file for the order services on one host, an `.env.example` with no secrets, and a `secrets/` folder that git ignores. It does not start Camunda.
- **`tools/size_deployment.py`**: the sizing formulas of the 8.10 sizing pages as code, applied to the order process (the three service tasks are read from `bpmn/day14_order_fulfillment.bpmn`).
- **`tools/validate_deploy.py`**: the checker that holds the three kinds of file to the rules below.
- **CI**: the `bpmn-and-python` job runs the checker with the schema check; a new `deploy-config` job runs `docker compose config` for both profiles; a new `helm-template` job renders the values with the chart and is **allowed to fail** until it has been read once (see "Not verified"). None of these has run on this commit.
- **`Day-29/`**: the snapshot. The topic is new and independent of the Java and Python projects, so it holds only today's files and the one model that defines the three job types.

## The picture

```mermaid
flowchart LR
  subgraph ns_orders["namespace order-services (restricted, default deny)"]
    app["order-app (StatefulSet, 1 replica)<br/>or order-worker (Deployment, Recreate, 1 replica)"]
    vol[("1 Gi volume<br/>stock.db (Python only)")]
    app --- vol
  end
  subgraph ns_oc["namespace orchestration (Helm release 'camunda')"]
    gw["service camunda-zeebe-gateway<br/>8080 REST, 26500 gRPC"]
    b["3 brokers, 3 partitions,<br/>replication factor 3"]
    gw --> b
  end
  es[("Elasticsearch<br/>secondary storage")]
  idp["OIDC identity provider"]
  pay["payment API"]
  prom["Prometheus (day 28)"]
  app -- "8080 / 26500, token" --> gw
  app -- "443" --> idp
  app -- "443" --> pay
  b --> es
  prom -- "9600" --> b
  hub["Hub release<br/>(Management Identity)"] -. "global.identity.service.url" .-> ns_oc
```

## Design choices worth remembering

- **Kubernetes with Helm is the production path; Compose is the small one.** The 8.10 Docker page says Docker images are fine for production on Linux, that the Compose files Camunda provides are for quick start, development and testing, and that a hardened Compose setup of your own "requires additional effort". So the Compose file here is only the order services' side of a single-host or pre-production setup. The production page makes the split topology (a Hub release and one release per Orchestration Cluster) the baseline for a new 8.10 deployment, and that is what the values file is written for.
- **One replica of the order services, and the old pod stops before the new one starts.** The inventory stock lives in the process (Java) or in a SQLite file on the pod's volume (Python). Two replicas would be two stocks and the same SKU could be sold twice; a rolling update would run old and new side by side. So the Python application is a StatefulSet with a volume claim and the Java worker a Deployment with strategy `Recreate`, and the checker enforces both. More than one replica needs the stock in a shared database first (the final project names PostgreSQL). Also, the Python application cannot run a subset of its workers (each needs at least one job slot), so it cannot be split into one deployment per job type either.
- **The same hardening in both places.** The namespace asks Pod Security Admission for the `restricted` profile (I read that profile today: no privilege escalation, non-root with a non-zero user, a seccomp profile, all capabilities dropped, a short list of volume types). Both workloads, and the Compose file, are written to pass it: read-only root file system, `/tmp` as a size-limited `emptyDir` (a `tmpfs` in Compose), no service account token, no published or declared ports, requests with the memory request equal to the limit. The image tag is a placeholder (`REPLACE_WITH_BUILD_TAG`) that the pipeline sets; `latest` is refused.
- **No secret is committed, and none is in a plain setting.** Client secret and payment token come from Kubernetes Secrets (mounted as files for Python, as `secretKeyRef` for Java) or from Compose secret files under `secrets/` which git ignores. The ConfigMaps hold only the paths. The checker refuses a secret-looking setting with a value, a `*_FILE` setting that points outside `/run/secrets/`, and any `Secret` object in the manifests.
- **Plain http only inside the cluster.** Day 27 made the Python client refuse credentials over plain http. The gateway inside the cluster speaks plain http (the production page says in-cluster connections are plaintext unless a service mesh encrypts them), so the refusal is lifted with `CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS` for that one address. The checker allows `http://` only for a `*.svc` or `*.svc.cluster.local` host and wants the flag exactly when such an address is used.
- **The models are deployed by the pipeline, not by the application.** The Java application can deploy its model when it starts; the manifests switch that off (`CAMUNDA_CLIENT_DEPLOYMENT_ENABLED=false`) so that a restarted pod never deploys a model nobody reviewed.
- **Network policy: the workers' half only.** `default-deny-all` plus one egress policy: DNS, the brokers on 8080 and 26500, and HTTPS to addresses outside the private ranges (payment API and identity provider). I deliberately did **not** ship the matching policy for the orchestration namespace: see the next section.
- **The numbers in the manifests are starting points.** 100m to 500m CPU and 256 MiB for the Python application, 250m to 1 CPU and 1 GiB for the Java worker (the image caps the heap at 75 %), 4 vCPU and 4 GiB per broker (the baseline of the sizing page). None of them was measured.

## What the orchestration namespace must allow

The ports come from the "required network traffic" table of the production Helm page: clients reach the Orchestration Cluster on 8080 and 26500 (TCP), brokers talk to each other on 26501 and 26502, probes and metrics use 9600. A policy that selects the brokers for **Ingress** makes every source it does not list unreachable, including other brokers, the ingress controller and Prometheus. That is why this file is not in `deploy/`: written alone it would break the cluster. It belongs in the full policy set of that namespace, written by whoever owns it. The workers' part would look like this (illustration, not applied, label `app.kubernetes.io/component: zeebe-broker` as in the page's affinity example, check it on your install with `kubectl get pods -n orchestration --show-labels`):

```yaml
# One rule of several. Without the others (brokers to brokers on 26501/26502, the ingress controller, Prometheus on
# 9600, the DNS and secondary storage egress of the brokers) this policy locks the cluster up.
- from:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: order-services
      podSelector:
        matchLabels:
          app.kubernetes.io/part-of: order-management
  ports:
    - { protocol: TCP, port: 8080 }
    - { protocol: TCP, port: 26500 }
```

## What the pages say about partitions, backpressure and workers

- **Partitions.** A partition holds up to about 1 GB of payload (sizing page); the number of partitions is usually a multiple of the replication factor, whose default is 3 (the page's example: 1 million instances of 4 KB is about 3.9 GB, so at least 4 partitions, in practice 6). Create-instance requests are spread round-robin; timer start events always run on partition 1. The cluster scaling page says partitions can be **added** to a running cluster and never removed, that backups are not allowed while it scales, that scaling partitions does not scale secondary storage, and that gateways are scaled separately. The production Helm page says the opposite about the chart value: `orchestration.partitionCount` "does not yet support dynamic scaling" and advises to over-provision. I do not know which holds for chart 15.5.1, so the values keep the baseline of 3 and the decision is open before go-live.
- **Replication.** An odd replication factor is recommended and it cannot exceed the number of brokers. With 3 the cluster survives one broker down, which is what the pod disruption budget (`maxUnavailable: 1`) protects; the checker refuses a budget that would allow losing the quorum.
- **Storage.** SSD only (the sizing page says HDD costs roughly half the throughput), about 4,000 sustained IOPS per broker for the baseline, and the StorageClass of the broker volumes must use the `Retain` reclaim policy: with `Delete` a removed claim means permanent loss of the broker's data. I did not find the Helm key for the volume size in the pages I read, so the values do not set it.
- **Backpressure.** Each partition limits the requests it accepts in flight; over the limit a request is rejected, which the client sees as `RESOURCE_EXHAUSTED` (HTTP 503 on REST). The algorithms are fixed, AIMD, Vegas, Gradient and Gradient2. The page's metrics are `zeebe_backpressure_requests_limit`, `zeebe_dropped_request_count_total`, `zeebe_received_request_count_total` and the stream processor latency histogram. **`CompleteJob` and `FailJob` are always accepted**, so a worker that finishes a job is never what overloads the cluster. Flow-control write limits (the page I read on day 28) are a separate mechanism.
- **Workers.** For the Java client: `maxJobsActive < threads x (job timeout / average handler duration)`; the page's own example, 30 threads, 1.8 s and 0.3 s, gives 180. The page says that formula is specific to the Java client and that other SDKs size capacity differently, so it says nothing about the Python application. Throughput is threads divided by handler duration, and a larger `maxJobsActive` only lengthens the queue inside the worker. Jobs are delivered at least once, so a worker must be idempotent. Many idle polling replicas cost the cluster (job streaming, which only the gRPC client supports, reduces that), and there is no built-in metric for a job backlog: the page suggests `camunda.client.worker.job.activated` minus `handled` staying near `maxJobsActive` as the sign that the workers are saturated.

## The sizing example, and what it tells the orders

`python tools/size_deployment.py report` applies the page's formulas to the order process. **The business inputs are mine, not measurements**: 50,000 orders on the peak day, an 8-hour window, the page's factor of 20, 2 KiB of variables per order, 150,000 orders in flight (about three days waiting on shipment), handler durations of 0.2 s for validation, 0.01 s for inventory and 1 s for payment (worst case 10 s, the payment API timeout of day 11). Change them with the options.

| | Result |
|---|---|
| Load | 1.74 orders/s and 5.21 tasks/s in the business window (3 service tasks per order, counted from the model); with the factor 20, 34.72 orders/s and 104.17 tasks/s |
| Against the baseline | the baseline of the sizing page sustains 100 completed tasks per second, measured on another, heavier process. The buffered peak is about that, the real peak far below |
| Partitions | 150,000 x 2 KiB = 0.29 GiB, so 1 partition is enough by payload; rounded to the replication factor that is 3, which is also the baseline |
| Disk per broker | 22.75 GiB by the page's formula, of the 64 GiB of the baseline |
| RocksDB memory | 410 MiB (10 % of 4 GiB) for 3 replicas = 137 MiB each; the floor of 32 MiB per partition is met, and 12 replicas per broker would still meet it |
| Workers at the real peak | payment holds 1.74 jobs, validation 0.35, inventory 0.02: the 4 execution threads of the Java worker (2.10 busy) and the job limits of both applications are enough |
| Workers with the factor 20 | payment would hold 34.7 jobs at once, against 4 slots in both applications; the 4 Java threads would need about 42 busy handlers |

Reading it: the cluster is not what limits this example, the payment worker is. A factor of 20 over the real peak would need about 35 payment slots, which is a different worker setting and, for Java, a different thread pool; the 8.10 pages give the formula and leave the decision to measurements. Some details of the page's arithmetic that I kept as written or noted: it cuts its peak rates after two decimals (5.2083 is shown as 5.20 and 104.1666 as 104.16) but rounds in its yearly example (1.157 is shown as 1.16), which the tests reproduce; the disk formula counts the leader replicas twice (`partitionsPerNode` includes leaders and `followerPartitionsPerNode` is written as partitions times replication factor over nodes); it gives no formula for `localState`, so I used the replicas a node holds times the page's "around 2 GB under heavy load" for RocksDB, and a reserve of 2 for `reserveForPartialSystemFailure`, which the page leaves open. Both are my assumptions and are labelled in the code.

## CI/CD notes

A template, not a pipeline: nothing in this repository deploys anything.

1. **On every pull request**: `python tools/validate_bpmn.py`, `python tools/validate_deploy.py --require-schema`, `pytest -q`, `mvn test` in `java/`, `docker compose config` for both profiles, and `helm template` of the values against a pinned chart. The first four run in the workflow today; `helm template` runs in a job that is allowed to fail until its output has been read.
2. **On the main branch**: build both images (`docker build java`, `docker build python`), tag them with the commit (never `latest`), push them to the registry your cluster pulls from. The manifests carry `REPLACE_WITH_BUILD_TAG`; the pipeline replaces it (for example with `sed`, `kustomize edit set image` or `helm`) in a copy, never in git. Image scanning and signing are good practice that I did not look up for 8.10, so they are not claimed here.
3. **Deploy, in this order**: the Hub release, then the Orchestration Cluster release (`helm upgrade --install` with a pinned `--version`, `--atomic` and a timeout are the usual flags; I did not check them against the 8.10 pages), then the process models (`python tools/camunda_ops.py deploy bpmn/day14_order_fulfillment.bpmn`, with the credentials of a client that may deploy, from a job that has them), then the order services (`kubectl apply` of `common/` and one implementation). Models go before the workers so that jobs of the new version have somebody to take them.
4. **Upgrades of the cluster** follow the upgrade page for the chart version (the 8.9 to 8.10 page moved several keys into `orchestration.extraConfiguration`, which the values already use). The brokers' pod disruption budget keeps one broker moving at a time.
5. **Rollback of the order services** is a redeploy of the previous tag. The stock of the Java worker is lost on restart; the Python one survives on its volume.

## What I checked, and how

- `python tools/validate_deploy.py --require-schema` reports `ok: 8 kubernetes objects, 2 workloads, 2 compose services, 1 values files, 20 placeholders to replace, 8 objects against the schema`. The 20 are the places you have to fill in: the `example.com` hosts and the image tags.
- The schema check is the offline `kubernetes-validate` package, strict, against Kubernetes 1.37 (the newest it knows). Which Kubernetes versions Camunda 8.10 supports I did not read, so passing that schema says the objects are well formed, not that your cluster accepts them.
- `docker compose config` expands the Compose file for both profiles with placeholder values, and fails with a message naming the variable when the image or an address is missing.
- Mutation check: every rule of the checker has a test that breaks a good copy of the files in exactly that way and expects the message: 142 tests in `tests/test_day29_deploy.py`, 31 in `tests/test_day29_sizing.py` (the page's four worked examples, then the order example), and 28 more in `tests/test_day29_repo.py`. The first two groups, 173 tests, run unchanged from inside the `Day-29` folder.
- The environment names of the Python ConfigMap were each found in the application's source; the Java names follow Spring's rule and are the same as in `java/.env.example`. Compose and Kubernetes name the same settings (a test compares them).

## Not verified

- **Nothing was applied or rendered.** No `kubectl apply`, no `helm template`, no `docker compose up`: this machine has no cluster, no `helm`, no `kubectl` and no Docker daemon. The `helm-template` job is where the values meet the chart for the first time; they may need changes. I do not know that every key I used is accepted by chart 15.5.1, only that each appears on a page I read.
- **Doc conflicts I could not settle.** `orchestration.partitionCount` and dynamic scaling (above). The production page shows the secondary-storage replica count as `camunda.database.index.numberOfReplicas`, which looks stale next to the upgrade page's `camunda.data.secondary-storage.elasticsearch.number-of-replicas` that the values use. How the chart renders `podDisruptionBudget` with both `minAvailable: 0` and `maxUnavailable: 1` set is unknown (an empty value may be dropped, or the chart may refuse both).
- **Not found in the pages I read:** the Helm key for the broker volume size and storage class, a Camunda statement of the Kubernetes versions it supports, and the "allow required network traffic" install page, which I did not open (the table I used is from the production page).
- **The two applications have no health endpoint and expose no metrics.** There are no probes and no `ServiceMonitor` for the workers, so a worker that is alive but stuck is not detected, and the day 28 alerts watch only the cluster. A small health port is the first thing to add; the Python single-purpose entry points also cancel on SIGTERM without draining.
- **Untried:** the Java secret mount through `SPRING_CONFIG_IMPORT=optional:configtree:/run/secrets/` in the Compose file (a secret file named `camunda.client.auth.client-secret`), the way the Java starter treats an issuer URL with a client secret from the environment, and the Python image running as user 10001 with a read-only root file system (the Dockerfile sets the user and `/data`; I did not start it).
- **The numbers are not measurements**: resources, volume sizes, the 2 KiB payload, the handler durations, the 50,000 orders and the reserve of 2 in the disk formula. They are inputs to arithmetic.
- **The CI workflow has not run on this commit**, so the new steps and jobs are untested, including the `kubernetes-validate` install on the runner's Python.

## Questions answered

- **How do I deploy this for production?** Helm for the cluster (Hub release, then the Orchestration Cluster release), manifests for the order services in a restricted namespace with default-deny networking, models deployed by the pipeline. Compose only for one host.
- **How many partitions?** By payload, about 1 GB per partition, rounded up to a multiple of the replication factor; for the orders that is 1, so 3, the baseline. Over-provision if the chart cannot add partitions later.
- **What does backpressure mean for a worker?** Requests to the cluster may be rejected with `RESOURCE_EXHAUSTED`, except `CompleteJob` and `FailJob`, which are always accepted. A worker retries other calls with a back off; lowering the load, not raising the limit, is the cure.
- **How do I scale the workers?** By concurrency first (threads and job slots against handler duration and job timeout), by replicas only for workers that hold no state. Here that leaves payment and validation scalable and inventory not, until the stock leaves the process.
- **Compose or Kubernetes?** Kubernetes with Helm for production, as the docs say; Compose for development and a single host.

## What I learned

- The first thing a production design asks is what state each piece holds. Here one in-memory stock turned two "obviously stateless" workers into single replicas with a careful update strategy.
- A network policy is half of a pair. Writing only the half you own and saying so beats shipping one that locks the other namespace out.
- Two pages of the same docs can disagree (partition scaling), and a checker cannot settle that; the useful move is to write the conflict down next to the value it affects.
- Sizing arithmetic is only as good as its inputs, and the interesting result is not the cluster size but which component is short first.

## Follow-up to day 28

Day 28 could not tell which mechanism drives which backpressure metric. The 8.10 backpressure page lists `zeebe_backpressure_requests_limit`, `zeebe_dropped_request_count_total` and `zeebe_received_request_count_total` as the metrics of the request limit, and treats flow control as a separate mechanism, so the alert on dropped requests is about the request limit. It also says `CompleteJob` and `FailJob` are always accepted, which the day 28 runbook did not know.

## Sources

Read on 2026-12-26 (Asia/Kolkata), docs version 8.10, through Firecrawl. These notes are my own words; no text is copied from the pages.

- [Camunda Docker images](https://docs.camunda.io/docs/self-managed/deployment/docker/)
- [Harden Camunda Helm releases for production](https://docs.camunda.io/docs/self-managed/deployment/helm/install/production/)
- [Install an Orchestration Cluster release](https://docs.camunda.io/docs/self-managed/deployment/helm/install/topology/orchestration-release/)
- [Upgrade the Helm chart from 8.9 to 8.10](https://docs.camunda.io/docs/self-managed/upgrade/helm/890-to-8100/)
- [Kubernetes reference architecture](https://docs.camunda.io/docs/self-managed/reference-architecture/kubernetes/)
- [Sizing your environment](https://docs.camunda.io/docs/components/best-practices/architecture/sizing-your-environment/)
- [Self-Managed resource planning and sizing](https://docs.camunda.io/docs/components/best-practices/architecture/sizing-self-managed/)
- [Writing good workers](https://docs.camunda.io/docs/components/best-practices/development/writing-good-workers/)
- [Job workers](https://docs.camunda.io/docs/components/concepts/job-workers/)
- [Cluster scaling](https://docs.camunda.io/docs/self-managed/components/orchestration-cluster/zeebe/operations/cluster-scaling/)
- [Partitions](https://docs.camunda.io/docs/components/zeebe/technical-concepts/partitions/)
- [Backpressure](https://docs.camunda.io/docs/self-managed/components/orchestration-cluster/zeebe/operations/backpressure/)
- [Helm chart version matrix](https://helm.camunda.io/camunda-platform/version-matrix/)
- [Pod Security Standards](https://kubernetes.io/docs/concepts/security/pod-security-standards/) (kubernetes.io)
- Earlier days: [day 14](day14_testing_and_deployment.md), [day 20](day20_robust_order_processing.md), [day 21](day21_python_testing_and_deployment.md), [day 27](day27_security.md), [day 28](day28_monitoring.md), [day 28 runbook](day28_operations_runbook.md).
