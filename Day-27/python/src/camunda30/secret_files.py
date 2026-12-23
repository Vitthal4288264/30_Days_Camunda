"""Secrets from files: NAME_FILE=/path instead of NAME=value, for the three secrets this project reads.

Docker and Kubernetes can mount a secret as a file. A file does not show up in "docker inspect", in a crash report that
lists the environment, or in the environment of child processes, which a variable does.

Day 27: the two Camunda secrets can be read this way by every entry point (ConnectionSettings.from_environment with
secret_files=True), not only by the order application. The Java application of the plain-client track follows the same
rules in config/SecretFiles.java.

The messages name the variable and never quote the path or the content: a secret pasted into NAME_FILE by mistake must
not end up in a log.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

# The two secrets of the connection to Camunda, and all three the order application reads.
CAMUNDA_SECRET_VARIABLES = ("CAMUNDA_BASIC_AUTH_PASSWORD", "CAMUNDA_CLIENT_SECRET")
SECRET_VARIABLES = (*CAMUNDA_SECRET_VARIABLES, "PAYMENT_API_TOKEN")
SUFFIX = "_FILE"
# A sanity limit of this project: a password or a token is far shorter.
MAX_SECRET_BYTES = 8192


def resolve_secret_files(
    env: Mapping[str, str], names: Iterable[str] = SECRET_VARIABLES
) -> tuple[dict[str, str], list[str]]:
    """A copy of env in which each NAME_FILE that is set has put its content into NAME, and a list of problems.

    Only the variables in names are looked at; the default is all three secrets of the order application.
    """
    resolved = dict(env)
    problems: list[str] = []
    for name in names:
        path = (env.get(name + SUFFIX) or "").strip()
        if not path:
            continue
        if (env.get(name) or "").strip():
            problems.append(f"{name} and {name}{SUFFIX} are both set; set only one")
            continue
        try:
            with open(path, "rb") as file:
                data = file.read(MAX_SECRET_BYTES + 1)
            value = data.decode("utf-8").strip()  # editors and "echo" leave a newline at the end
        except (OSError, ValueError) as error:  # ValueError: not UTF-8, or a NUL byte in the path
            problems.append(f"{name}{SUFFIX}: the file cannot be read ({type(error).__name__})")
            continue
        if len(data) > MAX_SECRET_BYTES:
            problems.append(f"{name}{SUFFIX}: the file is larger than {MAX_SECRET_BYTES} bytes")
        elif not value:
            problems.append(f"{name}{SUFFIX}: the file is empty")
        elif "\n" in value or "\r" in value:
            problems.append(f"{name}{SUFFIX}: the file must hold one line")
        else:
            resolved[name] = value
    return resolved, problems
