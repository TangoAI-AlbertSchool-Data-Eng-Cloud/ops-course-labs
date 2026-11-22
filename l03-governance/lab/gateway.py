"""The gateway: where an application arrives and where its decision is read.

It does no scoring. It checks the form against its schema (lab/form.py):
a malformed application is refused at once with HTTP 422 and the reason, so
the applicant can correct it. A valid one gets an id at once (HTTP 202) and
goes on a queue for the decider. Answering at once is what keeps this
synchronous API fast while the decision takes seconds.
"""

import json
import time
import uuid

from fastapi import FastAPI, HTTPException

from lab.common import REDIS, instrument
from lab.form import Application, to_codes

app = FastAPI(title="gateway")
instrument(app, "gateway")

# What a status read sends back. The answers themselves are not returned:
# they are personal data the caller already has.
SHOWN = ("status", "decision", "letter", "reason", "submitted_at", "finished_at")


@app.post("/applications", status_code=202)
def submit(application: Application):
    # FastAPI has already checked the body against the schema: reaching this
    # line means every answer is present, typed, an allowed option, in range.
    app_id = uuid.uuid4().hex
    REDIS.hset(f"app:{app_id}", mapping={
        "applicant_ref": application.applicant_ref,
        "form_version": application.form_version,
        # The model's input, each option turned into its code.
        "features": json.dumps(to_codes(application.answers.model_dump())),
        "status": "queued",
        "submitted_at": time.time(),
    })
    # The decider takes work from the other end of this list.
    REDIS.rpush("queue:decisions", app_id)
    return {"id": app_id, "status": "queued"}


@app.get("/applications/{app_id}")
def status(app_id: str):
    record = REDIS.hgetall(f"app:{app_id}")
    if not record:
        raise HTTPException(status_code=404, detail="unknown application")
    return {key: record[key] for key in SHOWN if key in record}
