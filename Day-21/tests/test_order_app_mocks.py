"""Day 21: the order application with the Camunda client mocked. No network and no stand-in server.

test_order_app.py (day 20) runs the real SDK against a stand-in server: it shows what goes over the wire, and it needs
sockets and waiting. Here the client is a mock built from the real class (create_autospec), so a method or an argument
that the SDK does not have fails the test. These tests look only at what the application does with its client: which
workers it asks for, which handler each one gets, how it stops them, and what it does when one of them fails.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest
from camunda_orchestration_sdk import CamundaAsyncClient

from camunda30 import order_app
from camunda30.app_settings import AppSettings
from camunda30.config import ConnectionSettings
from camunda30.inventory import InMemoryInventory
from camunda30.payment import HttpPaymentClient, PaymentApiSettings, PaymentResponse

JOB_TYPES = ["validate-customer", "reserve-inventory", "process-payment"]
CUSTOMER = {"customerId": "C-1001", "name": "Asha Rao", "email": "asha@example.com", "country": "IN"}
ORDER = {
    "orderId": "A-5001", "customerId": "C-1001", "amount": 100, "currency": "INR",
    "items": [{"sku": "BOLT-10", "quantity": 2}],
}


class FakeWorker:
    """What serve() uses of a JobWorker. Written by hand because running, active_jobs and polling_task are set in the
    SDK's __init__, where create_autospec cannot see them; the day 20 tests are the ones that notice a change there."""

    def __init__(self, config, callback):
        self.config, self.callback = config, callback
        self.running = True
        self.active_jobs = 0
        self.polling_task = asyncio.get_running_loop().create_future()
        self.aclose = AsyncMock()


class Harness:
    """serve() as a task, around a mocked client and a mocked payment client."""

    def __init__(self, *, cannot_create=None, **env):
        self.workers = {}
        self.client = create_autospec(CamundaAsyncClient, instance=True)
        self.client.__aenter__.return_value = self.client

        def create_job_worker(config, callback):
            if config.job_type == cannot_create:
                raise RuntimeError("no such worker")
            worker = self.workers[config.job_type] = FakeWorker(config, callback)
            return worker

        self.client.create_job_worker.side_effect = create_job_worker
        self.payments = create_autospec(HttpPaymentClient, instance=True)
        self.payments.__aenter__.return_value = self.payments
        self.payments.charge.return_value = PaymentResponse("pay-1", "APPROVED", None)
        self.stop, self.force = asyncio.Event(), asyncio.Event()
        app = AppSettings.from_environment(env)
        self.task = asyncio.create_task(
            order_app.serve(
                ConnectionSettings(),
                PaymentApiSettings(),
                app,
                InMemoryInventory(app.stock),
                stop=self.stop,
                force=self.force,
                client_factory=lambda settings: self.client,
                payments_factory=lambda settings: self.payments,
            )
        )

    async def started(self):
        for _ in range(100):
            if len(self.workers) == len(JOB_TYPES):
                return
            await asyncio.sleep(0)
        raise AssertionError("the workers were not created")

    async def ended(self):
        return await asyncio.wait_for(self.task, 5)

    def assert_everything_was_closed(self):
        for worker in self.workers.values():
            worker.aclose.assert_awaited_once()
        self.client.__aexit__.assert_awaited_once()
        self.payments.__aexit__.assert_awaited_once()


def job(variables):
    """A job context with the attributes the three handlers read."""
    context = MagicMock(retries=3, job_key="7", process_instance_key="1007")
    context.variables.to_dict.return_value = variables
    return context


def test_one_worker_per_job_type_with_the_limits_of_the_settings_and_all_are_closed():
    async def scenario():
        harness = Harness(ORDER_APP_PROCESS_PAYMENT_MAX_JOBS="2", ORDER_APP_PROCESS_PAYMENT_TIMEOUT_SECONDS="90")
        await harness.started()
        harness.stop.set()
        assert await harness.ended() == 0
        assert list(harness.workers) == JOB_TYPES
        assert harness.client.create_job_worker.call_count == 3
        payment = harness.workers["process-payment"].config
        assert (payment.max_concurrent_jobs, payment.job_timeout_milliseconds) == (2, 90_000)
        assert not any(worker.running for worker in harness.workers.values())
        assert all(worker.polling_task.cancelled() for worker in harness.workers.values())
        harness.assert_everything_was_closed()

    asyncio.run(scenario())


def test_each_job_type_is_given_its_own_handler():
    async def scenario():
        harness = Harness()
        await harness.started()
        callbacks = {job_type: worker.callback for job_type, worker in harness.workers.items()}
        validated = await callbacks["validate-customer"](job({"customer": CUSTOMER}))
        reserved = await callbacks["reserve-inventory"](job({"order": ORDER}))
        charged = await callbacks["process-payment"](job({"order": ORDER}))
        harness.stop.set()
        await harness.ended()
        assert validated["customerValid"] is True
        assert reserved["reservationStatus"] == "RESERVED"
        assert charged["paymentStatus"] == "APPROVED"
        harness.payments.charge.assert_awaited_once()
        assert harness.payments.charge.await_args.args[1] == "order-A-5001"

    asyncio.run(scenario())


def test_a_worker_that_cannot_be_created_closes_the_ones_before_it():
    async def scenario():
        harness = Harness(cannot_create="process-payment")
        with pytest.raises(RuntimeError, match="no such worker"):
            await harness.ended()
        assert list(harness.workers) == JOB_TYPES[:2]
        harness.assert_everything_was_closed()

    asyncio.run(scenario())


def test_a_worker_whose_polling_fails_ends_the_run_with_its_error():
    async def scenario():
        harness = Harness()
        await harness.started()
        harness.workers["reserve-inventory"].polling_task.set_exception(ValueError("unreadable answer"))
        with pytest.raises(ValueError, match="unreadable answer"):
            await harness.ended()
        harness.assert_everything_was_closed()

    asyncio.run(scenario())


@pytest.mark.parametrize(("forced", "cancelled"), [(False, 0), (True, 1)])
def test_a_stop_waits_for_the_running_job_unless_it_is_forced(forced, cancelled):
    async def scenario():
        harness = Harness()
        await harness.started()
        busy = harness.workers["process-payment"]
        busy.active_jobs = 1
        harness.stop.set()
        await asyncio.sleep(3 * order_app.DRAIN_CHECK_SECONDS)
        assert not harness.task.done(), "it did not wait for the job"
        if forced:
            harness.force.set()
        else:
            busy.active_jobs = 0
        assert await harness.ended() == cancelled
        harness.assert_everything_was_closed()

    asyncio.run(scenario())


def test_the_mock_refuses_what_the_real_client_would_refuse():
    client = create_autospec(CamundaAsyncClient, instance=True)
    with pytest.raises(TypeError):
        client.create_job_worker(config=None, callbak=None)  # a misspelled argument
    with pytest.raises(AttributeError):
        client.create_worker  # noqa: B018 (a method the SDK does not have)
    assert isinstance(client.create_process_instance, AsyncMock)  # coroutines are mocked as coroutines
