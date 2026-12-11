"""Every test starts with no CAMUNDA_* or ZEEBE_* variables and no proxy, so nothing from the machine leaks in.

The SDK reads os.environ itself when it builds a client, which is why this runs before every test, not only the ones
that call the settings code.
"""

import os

import pytest


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("CAMUNDA_", "ZEEBE_")):
            monkeypatch.delenv(name)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    # The stand-in cluster listens on the loopback interface only.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
