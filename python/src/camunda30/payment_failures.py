"""What a failed payment call should lead to, and how long to wait before trying again. The twin of
PaymentFailurePolicy.java from day 12. No Camunda types, so the rules can be tested and reused on their own.

The status codes are read the way the made-up API of this project uses them. A real payment provider documents its own
meanings, and those decide. tests/java_payment_cases.json holds the Java answer for every status from 100 to 599, and a
test compares this module with it.
"""

from __future__ import annotations

import enum

from .payment import PaymentApiError

# Back-off in milliseconds, which is the unit of JobFailure(retry_back_off=...) (see docs/day19_python_payment_failures.md).
FIRST_BACK_OFF_MS = 10_000
LAST_BACK_OFF_MS = 60_000


class Reaction(enum.Enum):
    RETRY_LATER = "RETRY_LATER"
    """The same call may work later. It will carry the same idempotency key."""

    REJECT = "REJECT"
    """The API refused this charge. Sending it again gives the same answer, so the process has to decide."""

    NEEDS_OPERATOR = "NEEDS_OPERATOR"
    """The setup or the shape of the request is wrong. Someone has to fix it before another try makes sense."""


def reaction_to(failure: PaymentApiError) -> Reaction:
    status = failure.status_code
    if status is None:
        # No response at all: a timeout, a refused or a broken connection.
        return Reaction.RETRY_LATER
    if status in (409, 422):
        return Reaction.REJECT
    # A 2xx ends up here when the answer was unusable. The charge may have happened, and asking again with the same key
    # is how to find out.
    may_recover = status in (408, 429) or status >= 500 or 200 <= status < 300
    return Reaction.RETRY_LATER if may_recover else Reaction.NEEDS_OPERATOR


def retry_back_off_ms(retries_left: int) -> int:
    """How long the engine should wait before the job can be activated again.

    retries_left is the number of retries the job will have after this failure. With retries="3" in the model that is
    2 after the first failure and 1 after the second; at 0 there is an incident and the wait does not matter.
    """
    return FIRST_BACK_OFF_MS if retries_left >= 2 else LAST_BACK_OFF_MS
