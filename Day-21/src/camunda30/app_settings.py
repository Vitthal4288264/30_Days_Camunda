"""The settings of the order application that are not about connecting: worker limits, shutdown, logs, inventory.

Everything comes from environment variables, is checked before a worker starts, and has a default, so an empty
environment works against a local cluster. The defaults are the numbers of the single workers (days 16, 17 and 19),
which are the ones of the Java application.yaml.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from . import customer_validation_worker, order_workers, payment_worker
from .config import ConfigurationError
from .inventory import DEFAULT_STOCK, parse_stock
from .logs import FORMATS, LEVELS

PREFIX = "ORDER_APP_"
DRAIN_VARIABLE = PREFIX + "DRAIN_SECONDS"
LOG_LEVEL_VARIABLE = PREFIX + "LOG_LEVEL"
LOG_FORMAT_VARIABLE = PREFIX + "LOG_FORMAT"
STOCK_VARIABLE = order_workers.STOCK_SETTING
DATABASE_VARIABLE = "INVENTORY_DB"

DEFAULT_DRAIN_SECONDS = 15
# Sanity limits of this project, not of Camunda.
MAX_JOBS_RANGE = (1, 200)
JOB_TIMEOUT_RANGE = (5, 3600)
DRAIN_RANGE = (0, 600)


@dataclass(frozen=True)
class WorkerLimits:
    """How many jobs of one type are held at once, and for how long each one belongs to this worker."""

    max_jobs: int
    job_timeout_seconds: int


DEFAULT_LIMITS: Mapping[str, WorkerLimits] = MappingProxyType(
    {
        module_type: WorkerLimits(max_jobs, timeout_ms // 1000)
        for module_type, max_jobs, timeout_ms in (
            (
                customer_validation_worker.JOB_TYPE,
                customer_validation_worker.MAX_CONCURRENT_JOBS,
                customer_validation_worker.JOB_TIMEOUT_MS,
            ),
            (order_workers.JOB_TYPE, order_workers.MAX_CONCURRENT_JOBS, order_workers.JOB_TIMEOUT_MS),
            (payment_worker.JOB_TYPE, payment_worker.MAX_CONCURRENT_JOBS, payment_worker.JOB_TIMEOUT_MS),
        )
    }
)
JOB_TYPES = tuple(DEFAULT_LIMITS)


def max_jobs_variable(job_type: str) -> str:
    return f"{PREFIX}{job_type.upper().replace('-', '_')}_MAX_JOBS"


def job_timeout_variable(job_type: str) -> str:
    return f"{PREFIX}{job_type.upper().replace('-', '_')}_TIMEOUT_SECONDS"


def environment_variables() -> tuple[str, ...]:
    """Every name this module reads. A test compares it with .env.example."""
    per_type = tuple(name(job_type) for job_type in JOB_TYPES for name in (max_jobs_variable, job_timeout_variable))
    return per_type + (DRAIN_VARIABLE, LOG_LEVEL_VARIABLE, LOG_FORMAT_VARIABLE, STOCK_VARIABLE, DATABASE_VARIABLE)


@dataclass(frozen=True)
class AppSettings:
    limits: Mapping[str, WorkerLimits]
    drain_seconds: int
    log_level: str
    log_format: str
    stock: Mapping[str, int]
    stock_was_set: bool
    database: str | None  # None: the inventory lives in memory

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> AppSettings:
        """Raises ConfigurationError listing every problem found."""
        env = os.environ if env is None else env
        problems: list[str] = []

        def text(name: str) -> str:
            return (env.get(name) or "").strip()

        def number(name: str, default: int, allowed: tuple[int, int]) -> int:
            raw = text(name)
            if not raw:
                return default
            low, high = allowed
            # isdecimal() alone would accept digits of other scripts.
            if raw.isascii() and raw.isdecimal() and len(raw) <= 9 and low <= int(raw) <= high:
                return int(raw)
            problems.append(f"{name} must be a whole number from {low} to {high}")
            return default

        def choice(name: str, default: str, allowed: tuple[str, ...], normalize) -> str:
            value = normalize(text(name) or default)
            if value not in allowed:
                problems.append(f"{name} must be one of {', '.join(allowed)}")
                return default
            return value

        limits = {
            job_type: WorkerLimits(
                number(max_jobs_variable(job_type), default.max_jobs, MAX_JOBS_RANGE),
                number(job_timeout_variable(job_type), default.job_timeout_seconds, JOB_TIMEOUT_RANGE),
            )
            for job_type, default in DEFAULT_LIMITS.items()
        }
        drain = number(DRAIN_VARIABLE, DEFAULT_DRAIN_SECONDS, DRAIN_RANGE)
        level = choice(LOG_LEVEL_VARIABLE, "INFO", LEVELS, str.upper)
        log_format = choice(LOG_FORMAT_VARIABLE, "text", FORMATS, str.lower)
        stock: dict[str, int] = {}
        try:
            stock = parse_stock(text(STOCK_VARIABLE) or DEFAULT_STOCK)
        except ValueError as error:
            problems.append(f"{STOCK_VARIABLE}: {error}")
        database = text(DATABASE_VARIABLE) or None
        # ":memory:" and "file:" names mean something else to SQLite than a file of that name.
        if database and (database.startswith((":", "file:")) or "\0" in database):
            problems.append(f"{DATABASE_VARIABLE} must be the path of a file; leave it empty to keep the stock in memory")

        if problems:
            raise ConfigurationError(problems)
        return cls(limits, drain, level, log_format, stock, bool(text(STOCK_VARIABLE)), database)

    def describe(self) -> str:
        """One line for a log. No secret is part of these settings."""
        workers = ", ".join(
            f"{job_type} {limit.max_jobs} jobs/{limit.job_timeout_seconds} s" for job_type, limit in self.limits.items()
        )
        inventory = f"database {self.database}" if self.database else "in memory"
        return f"{workers}; drain {self.drain_seconds} s; inventory {inventory}; logs {self.log_level} {self.log_format}"
