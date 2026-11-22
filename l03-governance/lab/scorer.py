"""The scorer: a credit model behind an HTTP API.

POST /score        one application -> approve, refer or decline, with reasons
POST /score_batch  many feature records -> their probabilities (nightly job)

At degradation level 3 it uses the scorecard instead of the main model.
"""

import json
from pathlib import Path

import joblib
import numpy as np
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter, Histogram
from pydantic import BaseModel

from lab.common import degradation_level, fault_on, instrument
from lab.data import FEATURES, LABELS, QUESTIONS, load_rows

# Trained into the image by lab/train.py.
MODELS_DIR = Path("/app/models")
CARD = json.loads((MODELS_DIR / "models.json").read_text())   # versions and holdout AUC
MODELS = {name: joblib.load(MODELS_DIR / f"{name}.joblib") for name in CARD}

# The two thresholds turn a probability of repaying into a decision. Between
# them, a person decides ("refer"): the model is not sure enough either way.
APPROVE_AT = 0.65
DECLINE_BELOW = 0.45

# A typical good applicant, used to explain a decision: each field is swapped
# in turn for this value, and the fields whose swap raises the score most are
# the reasons. Medians for numbers, the most common answer for codes.
_good = [r for r in load_rows() if r["credit_risk"] == 1]   # the 700 good risks
TYPICAL = {
    f: (float(np.median([r[f] for r in _good])) if f not in LABELS
        else max(LABELS[f], key=lambda code: sum(r[f] == code for r in _good)))
    for f in FEATURES
}

# The output-quality SLI is computed from this counter: approvals / all decisions.
DECISIONS = Counter("decisions_total", "Decisions made", ["decision", "model_version"])
SCORES = Histogram("decision_p_good", "Probability of repaying, per decision",
                   buckets=tuple(i / 10 for i in range(1, 11)))

app = FastAPI(title="scorer")
instrument(app, "scorer")


# Request bodies, validated by FastAPI before the handler runs.
class Features(BaseModel):
    features: dict[str, float]


class Batch(BaseModel):
    rows: list[dict[str, float]]


def _model() -> tuple[str, object]:
    """Which model answers: the main one, or the scorecard at level 3+."""
    if degradation_level() >= 3:
        return "scorecard", MODELS["scorecard"]
    if fault_on("scorer-down"):
        # The main model is unavailable; only the fallback could answer.
        raise HTTPException(status_code=503, detail="main model unavailable")
    return "gbm", MODELS["gbm"]


def _describe(field: str, value: float) -> str:
    """'Loan duration (months): 48', the form's own wording."""
    shown = LABELS[field].get(int(value), value) if field in LABELS else f"{value:g}"
    return f"{QUESTIONS[field]}: {shown}"


def assess(model, row: list) -> tuple[float, str, list[str]]:
    """One application -> (probability of repaying, decision, reasons).

    Also used by lab/card.py, so the model card counts exactly the reasons
    the platform gives.
    """
    # Row 0 is the application; row i+1 has field i swapped for the typical value.
    grid = np.array([row] + [row[:i] + [TYPICAL[f]] + row[i + 1:] for i, f in enumerate(FEATURES)])
    probabilities = model.predict_proba(grid)[:, 1]
    p_good = float(probabilities[0])   # the probability of repaying

    decision = ("approve" if p_good >= APPROVE_AT
                else "decline" if p_good < DECLINE_BELOW else "refer")
    reasons = []
    # Only a refusal or a referral needs its reasons stated.
    if decision != "approve":
        gains = probabilities[1:] - p_good   # how much each swap would raise the score
        # The three largest gains, ignoring any under one point.
        top = [i for i in np.argsort(gains)[::-1][:3] if gains[i] > 0.01]
        reasons = [_describe(FEATURES[i], row[i]) for i in top]
    return p_good, decision, reasons


@app.post("/score")
def score(body: Features):
    name, model = _model()
    row = [body.features[f] for f in FEATURES]   # in the order the model was trained on
    p_good, decision, reasons = assess(model, row)
    version = CARD[name]["version"]
    DECISIONS.labels(decision, version).inc()
    SCORES.observe(p_good)
    return {"decision": decision, "p_good": round(p_good, 4),
            "model_version": version, "reasons": reasons}


@app.post("/score_batch")
def score_batch(body: Batch):
    name, model = _model()
    grid = np.array([[r[f] for f in FEATURES] for r in body.rows])   # one row per loan
    return {"model_version": CARD[name]["version"],
            "p_good": [round(float(p), 4) for p in model.predict_proba(grid)[:, 1]]}
