"""The application form, as a schema the gateway checks before anything else.

The lender designs its own form, so it knows exactly what an application
must contain: the gateway rejects a malformed one at once, with an error the
applicant can act on, instead of queueing it. What a schema checks: that
every answer is present, has the right type, is one of the form's options,
and lies within range. What it cannot check: whether a valid value MEANS
what the model was trained on (incident I1, a loan duration in years).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from lab.data import FEATURES, LABELS

# The web form's releases. 2026.11 is in production; 2026.12 is the release
# behind incident I1: its duration question asks for YEARS, the model was
# trained on MONTHS, and the schema below, unchanged, accepts both.
FORM_VERSIONS = ("2026.11", "2026.12")

# The three numeric answers, with the range the form allows. Wider than the
# training data on purpose, as real forms are: 4 to 72 months was what the
# 1970s bank granted, not what a form must refuse.
RANGES = {
    "duration": (1, 120),       # the loan's length, up to ten years
    "amount": (100, 100_000),   # euros
    "age": (18, 99),            # years
}


def _answer_type(field: str):
    """A coded question accepts only the form's printed options."""
    if field in LABELS:
        return (Literal[tuple(LABELS[field].values())], ...)
    low, high = RANGES[field]
    return (int, Field(ge=low, le=high))   # a whole number within range


# The answers, one attribute per question, built from the code table so the
# form, the schema and the model can never list different options.
Answers = create_model(
    "Answers",
    __config__=ConfigDict(extra="forbid"),   # an unknown question is an error too
    **{field: _answer_type(field) for field in FEATURES},
)


class Application(BaseModel):
    """What the web form posts to the gateway."""
    model_config = ConfigDict(extra="forbid")
    applicant_ref: str = Field(pattern=r"^A\d{8}$")   # a pseudonym, never a name
    form_version: Literal[FORM_VERSIONS]               # which release of the form sent it
    answers: Answers


def to_codes(answers: dict) -> dict:
    """The model's input: each option replaced by its code, numbers kept."""
    codes = {}
    for field in FEATURES:
        value = answers[field]
        # Label -> code, the inverse of data.LABELS; numbers pass unchanged.
        codes[field] = ({label: code for code, label in LABELS[field].items()}[value]
                        if field in LABELS else int(value))
    return codes
