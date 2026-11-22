"""The world outside the platform: applicants, and what later happens to loans.

* Applicants arrive at RATE per second, each one a varied row of the data,
  sent as the answers to the lender's web form. The form's release is the
  world's, not the platform's: incidents `form-v2` and `form-broken` happen
  here, before the gateway.
* Some of them come back to read their decision.
* Each approved loan "matures" OUTCOME_DELAY seconds after approval (300 by
  default, standing for the months a real lender waits): it is repaid if the
  data says the applicant was a good risk, and defaults if not.

The platform never sees the data's outcome column; only this simulator does,
the way only time tells a lender who repays.
"""

import math
import os
import random
import threading
import time
from collections import deque

import httpx
from prometheus_client import Counter, start_http_server

from lab.common import REDIS, fault_on
from lab.data import load_rows, to_answers, vary

# All three are set in compose.yaml.
GATEWAY = os.environ.get("GATEWAY_URL", "http://gateway:8000")
RATE = float(os.environ.get("RATE", "2"))
OUTCOME_DELAY = int(os.environ.get("OUTCOME_DELAY", "300"))

SUBMITTED = Counter("world_applications_sent_total", "Applications sent to the gateway", ["outcome"])
OUTCOMES = Counter("loan_outcomes_total", "Matured approved loans, by what happened", ["outcome"])

# Unseeded: each run of the lab sends different applicants.
rng = random.Random()
rows = load_rows()
recent = deque(maxlen=2000)   # ids of recent applications, for the read-back


def form(row: dict) -> dict:
    """What the web form posts, in whichever release is live."""
    answers = to_answers(row)
    version = "2026.11"
    if fault_on("form-v2"):
        # I1: the new release asks for the duration in YEARS, rounded up, and
        # sends the number in the same field. 24 months becomes 2: still a
        # whole number between 1 and 120, so the schema accepts it.
        version = "2026.12"
        answers["duration"] = math.ceil(row["duration"] / 12)
    if fault_on("form-broken") and rng.random() < 0.04:
        del answers["savings"]   # a front-end bug: one answer never sent
    return {"applicant_ref": f"A{rng.randrange(10**8):08d}",   # a pseudonym, never a name
            "form_version": version, "answers": answers}


def submit(http: httpx.Client) -> None:
    row = vary(rng.choice(rows), rng)   # a real profile, a new amount
    try:
        reply = http.post(f"{GATEWAY}/applications", json=form(row))
        if reply.status_code == 422:
            # The gateway refused the form: the applicant sees why, and would retry.
            SUBMITTED.labels("rejected").inc()
            return
        reply.raise_for_status()
    except httpx.HTTPError:
        # The gateway failed or did not answer: the applicant goes away.
        SUBMITTED.labels("failed").inc()
        return
    app_id = reply.json()["id"]
    # The outcome is kept apart from the application, out of the platform's reach.
    REDIS.set(f"truth:{app_id}", row["credit_risk"], ex=OUTCOME_DELAY + 3600)
    recent.append((time.time(), app_id))
    SUBMITTED.labels("accepted").inc()


def applicants() -> None:
    # One HTTP client, kept open, as a real caller would.
    with httpx.Client(timeout=5) as http:
        while True:
            submit(http)
            # Arrivals at random intervals, RATE per second on average.
            time.sleep(rng.expovariate(RATE))


def readers() -> None:
    """A quarter of applicants check their decision about 20 seconds later."""
    with httpx.Client(timeout=5) as http:
        while True:
            # The oldest application first, once it is 20 seconds old.
            if recent and time.time() - recent[0][0] > 20:
                _, app_id = recent.popleft()
                if rng.random() < 0.25:
                    try:
                        http.get(f"{GATEWAY}/applications/{app_id}")
                    except httpx.HTTPError:
                        pass   # the gateway counts its own failures
            else:
                time.sleep(0.2)   # nothing old enough yet


def maturity() -> None:
    """Approved loans whose time has come are repaid or default."""
    while True:
        # Loans approved more than OUTCOME_DELAY seconds ago.
        due = REDIS.zrangebyscore("approved", 0, time.time() - OUTCOME_DELAY)
        for app_id in due:
            truth = REDIS.get(f"truth:{app_id}")
            if truth is not None:
                OUTCOMES.labels("repaid" if truth == "1" else "defaulted").inc()
            REDIS.zrem("approved", app_id)   # each loan matures once
        time.sleep(5)


def main() -> None:
    start_http_server(9100)
    # Three independent loops, one thread each.
    for target in (applicants, readers, maturity):
        threading.Thread(target=target, daemon=True).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
