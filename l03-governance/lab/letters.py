"""The decision letter: a fixed template that states the model's reasons.

A refusal must state its reasons exactly. A template guarantees that it
repeats them word for word; a language model would not. The other side of
that guarantee is incident I8: the template repeats whatever the model
says, including "Age (years): 24" or a sex, faithfully.

The template has a version, recorded with every decision, so that the audit
trail can say which wording an applicant received.
"""

LETTER_VERSION = "letter-2026.11"

# What the letter says about the applicant's rights after an automated
# refusal: an explanation, their point of view, a review by a person. The
# Consumer Credit Directive, Article 18(8)-(9), and the GDPR, Article 22(3).
RIGHTS = ("This decision was made by automated processing of the answers you gave. "
          "You may ask us to explain it, tell us your point of view, and ask a member "
          "of our credit team to review it.")

OUTCOMES = {
    "approve": "has been approved",
    "refer": "will be reviewed by a member of our credit team, who will contact you",
    "decline": "has not been approved",
}


def write(decision: str, reasons: list[str]) -> str:
    """The letter for one decision: the outcome, every reason, the rights."""
    lines = ["Dear applicant,", "", f"Your loan application {OUTCOMES[decision]}."]
    if reasons:
        # Each reason exactly as the scorer named it, in the form's own words.
        lines += ["", "The main factors in this decision were:"] + [f"- {r}" for r in reasons]
    if decision == "decline":
        lines += ["", RIGHTS]
    lines += ["", "Yours sincerely,", "The credit team"]
    return "\n".join(lines)
