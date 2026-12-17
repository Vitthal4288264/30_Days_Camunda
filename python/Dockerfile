# syntax=docker/dockerfile:1
#
# Day 21: the Python order application (camunda30-order-app) as a container image.
#
#   docker build -t order-app python          # from the repository root
#   docker build -t order-app .               # from inside python/ or Day-21/
#   docker run --rm order-app --check-config  # print the settings it would use, contact nothing
#
# The image holds no credentials, no cluster address and no process model. Settings are passed when the container
# starts (see .env.example and compose.yaml). Docker's default stop timeout (10 s) is shorter than the drain time of
# the application (15 s): stop it with "docker stop --time 30", or set stop_grace_period as compose.yaml does.

# ---- build stage: install the project and its dependencies into a virtual environment ----------------------------
FROM python:3.13-slim AS build
WORKDIR /build
COPY pyproject.toml ./
COPY src ./src
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir .

# ---- runtime stage: the interpreter and that environment, nothing else -------------------------------------------
FROM python:3.13-slim
COPY --from=build /opt/venv /opt/venv
# The only directory the application writes to, for INVENTORY_DB=/data/stock.db. A new named volume mounted here
# takes over this owner.
RUN install -d -o 10001 -g 10001 /data
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1

# A numeric user that is not root.
USER 10001:10001

# Exec form: the application is process 1 and receives SIGTERM itself. No EXPOSE and no HEALTHCHECK: it opens no port.
ENTRYPOINT ["camunda30-order-app"]
