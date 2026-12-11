# Day 15: connecting a Python application to Camunda 8.10

Snapshot of the day 15 work: the first day of the Python track. It is a new, independent project, so nothing is copied forward from the Java days. The cumulative copy lives in `python/`, the notes also in `docs/`. This folder is a Python project of its own.

## What was built

- `pyproject.toml`: Python 3.10 or later, `camunda-orchestration-sdk==10.4.6` (v10 of the SDK tracks Camunda 8.10), a `dev` extra with pytest, the `camunda30-check` command.
- `src/camunda30/`: connection settings read and checked from environment variables (none, basic or OAuth client credentials; secrets never printed), a factory for the synchronous and the asynchronous client, and a connection check that asks the cluster for its topology.
- `tests/`: 78 tests. The real SDK runs against a stand-in HTTP server on the loopback interface, which records what the SDK sent.
- `.env.example`: every variable the settings read. No secrets are committed.
- `day15_python_client.md`: the ecosystem, configuration table, how to run, what is verified and what is not, sources.

## How to run it

From inside this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                   # no cluster needed
python -m camunda30.connection_check        # needs a running cluster; documented, not executed
```

## What I learned

- The SDK's major version follows the server's minor version: SDK 10.x is for Camunda 8.10. An answer from a cluster that lacks 8.10-only fields (`brokerId`, partition `state`) ends in the SDK's `MissingRequiredFieldError`, which the check now reports.
- The REST address may be given with or without `/v2`; the SDK adds it.
- Explicit configuration beats the environment inside the SDK, but keys left out still come from the environment, blanks included.
- With only half of a basic-auth pair set, the SDK silently runs without authentication; with only a client id and secret, it silently picks the SaaS token URL. The settings layer refuses both.
- The OAuth client secret is sent in the body of a POST to the token URL, so that URL has to be https.

## Not verified yet

Nothing was run against a Camunda cluster; the stand-in server is not Camunda. The tests passed on Python 3.11, 3.12 and 3.13; Python 3.10, the minimum, is checked only by the `python-client` job of GitHub Actions.
