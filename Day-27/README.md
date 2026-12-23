# Day 27: securing the Java and Python integrations: OAuth2 clients, RBAC, secrets and tenants

Snapshot of the day 27 work. The cumulative copies live in `java/`, `python/`, `docs/`, `tools/` and `tests/`. This folder holds both projects as they were at the end of day 27 (`java/` and `python/`, copied whole, with the day's changes in them), the tool that sets up the access model (`camunda_security.py`) and what the tests cross-check it against: the four models it names (`day09_customer_validation.bpmn`, `day14_order_fulfillment.bpmn`, `day26_order_cancellation.bpmn`, `day26_payment_refund.bpmn`) and the shared tools (`camunda_ops.py`, `cancel_order.py`, `publish_payment_message.py`, `validate_bpmn.py`, `feel_subset.py`).

Full notes, including what was and was not verified, live once, in [docs/day27_security.md](../docs/day27_security.md); this folder holds no second copy.

## What was built

- `python/`: tenants (`CAMUNDA_TENANT_IDS`), credentials refused over plain `http` to another machine (switch: `CAMUNDA30_ALLOW_PLAINTEXT_CREDENTIALS`), the OAuth2 token never cached on disk, and `NAME_FILE` secrets for every entry point. New tests in `python/tests/test_security_settings.py`.
- `java/`: the same rules in `config/SecretFiles.java`, `TenantSettings.java` and `EnvironmentSettings.java`, and `CamundaClientFactory.create(settings, tenants)`. `ConnectionCheck` and `WorkerApp` read secret files and tenants. New tests: `SecretFilesTest`, `TenantSettingsTest`, more in `EnvironmentSettingsTest` and `CamundaClientFactoryTest`.
- `camunda_security.py`: four roles (`order-worker`, `order-api`, `order-operator`, `order-deployer`) with the permissions each needs, `plan` to read them, `apply --dry-run` to see the requests, `apply --yes` to send them. Every process id is checked against the models.
- `tests/test_day27_security_plan.py`: the tool, the roles against the workers, the API and the cancel script, and the Python and Java settings against each other.
- `.env.example` files in `java/` and `python/` name every new variable, with empty values.

## How to open or run it

- Without a cluster, from inside this folder: `python -m pytest -q` (needs pytest), `python camunda_security.py plan`, `python camunda_security.py apply --assign order-worker=orders-worker --tenant acme --dry-run`.
- Python project: `cd python`, `pip install -e ".[dev]"`, `python -m pytest -q`.
- Java project: `cd java`, `mvn test` (needs Maven Central). **It was not run on day 27**: the build environment could not download the dependencies. See the notes.
- With a secured cluster the commands are in the notes. **Documented, not executed.**
- Nothing here was run against a live cluster. The target is Camunda 8.10; the Java client Javadoc that was read is `8.10.0-alpha3`.

## What I learned

- Authentication says who is calling, authorization says what that caller may do, and both have to be switched on and configured.
- A worker is authorized per process, not per job type, and the failure when it is not is an empty poll.
- The cluster does not check that the ids in an authorization exist, so whatever creates them has to.
- Refusing a bad setting at start (plain `http` with a password, a tenant id of the wrong shape, a secret file that does not read) is cheaper than finding it in production.

## Not verified yet

Every request of `camunda_security.py` against a cluster; the permission a correlated cancel message needs; switching authorizations and multi-tenancy on; the Java build (`mvn test`) and the compile of `CamundaClientFactory`, `ConnectionCheck`, `WorkerApp` and their test; the Spring configtree line. The details are in the notes.
