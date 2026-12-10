# syntax=docker/dockerfile:1
#
# Day 14: the order worker (SpringWorkerApplication) as a container image.
#
#   docker build -t order-worker java          # from the repository root
#   docker build -t order-worker .             # from inside java/ or Day-14/
#
# The image holds no credentials and no cluster address. Everything is passed when the container starts, as
# environment variables (see .env.example and docker-compose.worker.yaml). Nothing here was built on the machine
# that wrote it (no Docker daemon there); the "docker" job in .github/workflows/ci.yml builds and starts it.

# ---- build stage: Maven and JDK 21 turn the sources into one runnable jar --------------------------------------
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /build

# The pom first, then the sources, so a change in src/ does not invalidate the layer holding the pom.
COPY pom.xml ./
COPY src ./src

# The cache mount keeps the downloaded dependencies between builds on the same machine. Tests are neither run nor
# compiled here ("mvn test" is its own step in CI): -DskipTests would still compile them, and the first CI run showed
# that a compile error in a test class then breaks the image build. The jar name comes from <finalName> in pom.xml.
RUN --mount=type=cache,target=/root/.m2 \
    mvn -B -ntp -Dmaven.test.skip=true package

# ---- runtime stage: a JRE and the jar, nothing else -------------------------------------------------------------
FROM eclipse-temurin:21-jre

WORKDIR /app
COPY --from=build --chown=10001:10001 /build/target/order-worker.jar /app/order-worker.jar

# A numeric user that is not root. The worker only talks to the network and writes nothing to disk.
USER 10001:10001

# -XX:MaxRAMPercentage lets the JVM size its heap from the container's memory limit instead of the host's.
# Add more flags by overriding JAVA_OPTS when the container starts.
ENV JAVA_OPTS="-XX:MaxRAMPercentage=75"

# No EXPOSE and no HEALTHCHECK: the worker opens no port, it only calls the cluster. "exec" makes the JVM
# process 1, so "docker stop" delivers SIGTERM to it and Spring Boot's shutdown hook closes the Camunda client.
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/order-worker.jar"]
