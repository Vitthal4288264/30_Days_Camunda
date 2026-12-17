"""The settings of the order application (day 20): defaults, every variable, and what is refused."""

import pytest

from camunda30 import customer_validation_worker, order_workers, payment_worker
from camunda30.app_settings import (
    DEFAULT_DRAIN_SECONDS,
    JOB_TYPES,
    AppSettings,
    WorkerLimits,
    environment_variables,
    job_timeout_variable,
    max_jobs_variable,
)
from camunda30.config import ConfigurationError
from camunda30.order_app import check_payment_timeout, read_settings, worker_configs
from camunda30.payment import PaymentApiSettings


def read(**env) -> AppSettings:
    return AppSettings.from_environment(env)


def problems(**env) -> tuple:
    with pytest.raises(ConfigurationError) as caught:
        read(**env)
    return caught.value.problems


def test_the_defaults_are_the_numbers_of_the_single_workers():
    settings = read()
    assert JOB_TYPES == ("validate-customer", "reserve-inventory", "process-payment")
    assert settings.limits == {
        "validate-customer": WorkerLimits(10, 30),
        "reserve-inventory": WorkerLimits(16, 30),
        "process-payment": WorkerLimits(4, 60),
    }
    assert (settings.drain_seconds, settings.log_level, settings.log_format) == (DEFAULT_DRAIN_SECONDS, "INFO", "text")
    assert settings.stock == {"BOLT-10": 100, "NUT-20": 100, "WASHER-30": 50}
    assert settings.database is None and not settings.stock_was_set


def test_blank_values_count_as_unset():
    assert read(**{name: "  " for name in environment_variables()}) == read()


def test_every_variable_is_read():
    env = {max_jobs_variable(job_type): str(n) for n, job_type in enumerate(JOB_TYPES, start=2)}
    env |= {job_timeout_variable(job_type): str(n * 100) for n, job_type in enumerate(JOB_TYPES, start=1)}
    env |= {
        "ORDER_APP_DRAIN_SECONDS": " 0 ",
        "ORDER_APP_LOG_LEVEL": "debug",
        "ORDER_APP_LOG_FORMAT": "JSON",
        "INVENTORY_SEED": "X=1",
        "INVENTORY_DB": " data/stock.db ",
    }
    assert set(env) == set(environment_variables())
    settings = AppSettings.from_environment(env)
    assert settings.limits == {
        "validate-customer": WorkerLimits(2, 100),
        "reserve-inventory": WorkerLimits(3, 200),
        "process-payment": WorkerLimits(4, 300),
    }
    assert (settings.drain_seconds, settings.log_level, settings.log_format) == (0, "DEBUG", "json")
    assert settings.stock == {"X": 1} and settings.stock_was_set and settings.database == "data/stock.db"


def test_the_names_are_built_from_the_job_type():
    assert max_jobs_variable("process-payment") == "ORDER_APP_PROCESS_PAYMENT_MAX_JOBS"
    assert job_timeout_variable("validate-customer") == "ORDER_APP_VALIDATE_CUSTOMER_TIMEOUT_SECONDS"


def test_the_limits_reach_the_worker_configurations_and_the_rest_stays():
    env = {max_jobs_variable("reserve-inventory"): "7", job_timeout_variable("process-payment"): "90"}
    configs = {config.job_type: config for config in worker_configs(AppSettings.from_environment(env))}
    assert configs["reserve-inventory"].max_concurrent_jobs == 7
    assert configs["process-payment"].job_timeout_milliseconds == 90_000
    assert configs["validate-customer"] == customer_validation_worker.worker_config()
    for single in (order_workers.inventory_worker_config(), payment_worker.worker_config()):
        together = configs[single.job_type]
        assert (together.worker_name, together.fetch_variables) == (single.worker_name, single.fetch_variables)
        assert together.request_timeout_milliseconds == single.request_timeout_milliseconds


@pytest.mark.parametrize(
    ("name", "value"),
    [
        (max_jobs_variable("validate-customer"), "0"),
        (max_jobs_variable("validate-customer"), "201"),
        (max_jobs_variable("reserve-inventory"), "-1"),
        (max_jobs_variable("reserve-inventory"), "1.5"),
        (max_jobs_variable("process-payment"), "١٠"),  # Arabic-Indic digits: int() would accept them
        (max_jobs_variable("process-payment"), "1_0"),
        (job_timeout_variable("validate-customer"), "4"),
        (job_timeout_variable("process-payment"), "3601"),
        ("ORDER_APP_DRAIN_SECONDS", "601"),
        ("ORDER_APP_DRAIN_SECONDS", "9" * 5000),
    ],
)
def test_a_number_outside_its_range_is_refused_by_name_without_its_value(name, value):
    (problem,) = problems(**{name: value})
    assert problem.startswith(f"{name} must be a whole number from ") and value not in problem.split(" from ")[0]


def test_the_edges_of_the_ranges_are_accepted():
    env = {
        max_jobs_variable("validate-customer"): "200", max_jobs_variable("process-payment"): "1",
        job_timeout_variable("reserve-inventory"): "5", job_timeout_variable("process-payment"): "3600",
        "ORDER_APP_DRAIN_SECONDS": "600",
    }
    assert AppSettings.from_environment(env).drain_seconds == 600


@pytest.mark.parametrize("database", [":memory:", "file:stock.db?mode=memory", ":x"])
def test_a_database_name_that_sqlite_reads_as_something_else_is_refused(database):
    assert problems(INVENTORY_DB=database) == (
        "INVENTORY_DB must be the path of a file; leave it empty to keep the stock in memory",
    )


def test_every_problem_is_reported_at_once():
    found = problems(
        ORDER_APP_LOG_LEVEL="loud", ORDER_APP_LOG_FORMAT="xml", INVENTORY_SEED="BOLT-10",
        ORDER_APP_DRAIN_SECONDS="soon",
    )
    assert len(found) == 4
    assert "ORDER_APP_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR" in found
    assert "ORDER_APP_LOG_FORMAT must be one of text, json" in found
    assert "INVENTORY_SEED: a stock entry must look like SKU=quantity" in found


def test_the_description_is_one_line_with_all_limits():
    line = read(INVENTORY_DB="stock.db").describe()
    assert "\n" not in line and "process-payment 4 jobs/60 s" in line and "database stock.db" in line
    assert "inventory in memory" in read().describe()


@pytest.mark.parametrize(("http", "job"), [("10", "10"), ("30", "20"), ("90", "")])
def test_the_payment_call_has_to_end_before_its_job(http, job):
    app = read(**{job_timeout_variable("process-payment"): job})
    payment = PaymentApiSettings.from_environment({"PAYMENT_API_TIMEOUT_SECONDS": http})
    with pytest.raises(ConfigurationError, match="must be shorter than ORDER_APP_PROCESS_PAYMENT_TIMEOUT_SECONDS"):
        check_payment_timeout(app, payment)


def test_a_longer_job_timeout_allows_a_longer_payment_call():
    check_payment_timeout(
        read(**{job_timeout_variable("process-payment"): "120"}),
        PaymentApiSettings.from_environment({"PAYMENT_API_TIMEOUT_SECONDS": "90"}),
    )


def test_the_problems_of_all_three_groups_come_together_and_hold_no_secret(tmp_path):
    token = tmp_path / "token"
    token.write_text("SECRET-token")
    env = {
        "CAMUNDA_BASIC_AUTH_USERNAME": "demo",
        "PAYMENT_API_BASE_URL": "nope",
        "PAYMENT_API_TOKEN_FILE": str(token),
        "ORDER_APP_LOG_FORMAT": "xml",
        "CAMUNDA_CLIENT_SECRET_FILE": str(tmp_path / "missing"),
    }
    with pytest.raises(ConfigurationError) as caught:
        read_settings(env)
    text = "; ".join(caught.value.problems)
    for expected in ("CAMUNDA_CLIENT_SECRET_FILE", "CAMUNDA_BASIC_AUTH_PASSWORD", "PAYMENT_API_BASE_URL", "ORDER_APP_LOG_FORMAT"):
        assert expected in text
    assert "SECRET-token" not in text
