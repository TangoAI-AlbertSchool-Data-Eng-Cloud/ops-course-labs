"""The applicants: the South German Credit data, and the forms made from it.

Every application the lab receives is one row of this public dataset, lightly
varied, and sent as the answers to the lender's web form: each coded field as
the option the applicant ticked, each number as typed.
"""

import random
from pathlib import Path

# The file ships with the lab (CC BY 4.0, see data/README.md).
DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "SouthGermanCredit.asc"

# The file's columns are German abbreviations; the code table that ships with
# it gives each one an English name. Order matters: it is the file's order.
COLUMNS = {
    "laufkont": "status",
    "laufzeit": "duration",
    "moral": "credit_history",
    "verw": "purpose",
    "hoehe": "amount",
    "sparkont": "savings",
    "beszeit": "employment_duration",
    "rate": "installment_rate",
    "famges": "personal_status_sex",
    "buerge": "other_debtors",
    "wohnzeit": "present_residence",
    "verm": "property",
    "alter": "age",
    "weitkred": "other_installment_plans",
    "wohn": "housing",
    "bishkred": "number_credits",
    "beruf": "job",
    "pers": "people_liable",
    "telef": "telephone",
    "gastarb": "foreign_worker",
    "kredit": "credit_risk",
}

# What the model is allowed to see. `credit_risk` is the outcome (1 good,
# 0 bad): it is what the lender learns months later, never an input.
FEATURES = [name for name in COLUMNS.values() if name != "credit_risk"]

# The three numeric fields, with the range each takes in the data.
NUMERIC = {
    "duration": (4, 72),        # months
    "amount": (250, 20000),     # euros (the data is in Deutsche Mark, see data/README.md)
    "age": (18, 80),            # years
}

# Every other field is a code. The labels are the code table's, with "DM"
# written as "EUR": they are the options printed on the application form.
LABELS = {
    # Checking account: what is in it, or whether there is one.
    "status": {1: "no checking account", 2: "below 0 EUR", 3: "0 to 200 EUR",
               4: "200 EUR or more, or salary for at least 1 year"},
    # How the applicant repaid credits before.
    "credit_history": {0: "delay in paying off in the past",
                       1: "critical account or other credits elsewhere",
                       2: "no credits taken or all credits paid back duly",
                       3: "existing credits paid back duly till now",
                       4: "all credits at this bank paid back duly"},
    "purpose": {0: "others", 1: "car (new)", 2: "car (used)", 3: "furniture or equipment",
                4: "radio or television", 5: "domestic appliances", 6: "repairs",
                7: "education", 8: "vacation", 9: "retraining", 10: "business"},
    # Savings account balance.
    "savings": {1: "unknown or no savings account", 2: "below 100 EUR",
                3: "100 to 500 EUR", 4: "500 to 1000 EUR", 5: "1000 EUR or more"},
    "employment_duration": {1: "unemployed", 2: "less than 1 year", 3: "1 to 4 years",
                            4: "4 to 7 years", 5: "7 years or more"},
    # Monthly instalments as a share of disposable income.
    "installment_rate": {1: "35% or more", 2: "25% to 35%", 3: "20% to 25%", 4: "below 20%"},
    # Two attributes in one field, as the original form had them. Code 2
    # mixes women who are not single with single men.
    "personal_status_sex": {1: "male, divorced or separated",
                            2: "female, non-single, or male, single",
                            3: "male, married or widowed", 4: "female, single"},
    "other_debtors": {1: "none", 2: "co-applicant", 3: "guarantor"},
    "present_residence": {1: "less than 1 year", 2: "1 to 4 years",
                          3: "4 to 7 years", 4: "7 years or more"},
    # The most valuable thing the applicant owns.
    "property": {1: "unknown or no property", 2: "car or other",
                 3: "building society savings or life insurance", 4: "real estate"},
    "other_installment_plans": {1: "bank", 2: "stores", 3: "none"},
    "housing": {1: "for free", 2: "rent", 3: "own"},
    "number_credits": {1: "1", 2: "2 to 3", 3: "4 to 5", 4: "6 or more"},
    # The applicant's job, in four bands.
    "job": {1: "unemployed or unskilled, non-resident", 2: "unskilled, resident",
            3: "skilled employee or official",
            4: "manager, self-employed or highly qualified employee"},
    "people_liable": {1: "3 or more", 2: "0 to 2"},
    "telephone": {1: "no", 2: "yes, under the applicant's name"},
    "foreign_worker": {1: "yes", 2: "no"},
}

# The question each field answers on the form. The decision letter quotes
# these, so the letter and the form use the same words.
QUESTIONS = {
    "status": "Checking account balance",
    "duration": "Loan duration (months)",
    "credit_history": "Credit history",
    "purpose": "Purpose of the loan",
    "amount": "Amount requested (EUR)",
    "savings": "Savings",
    "employment_duration": "Employed at current employer for",
    "installment_rate": "Instalments as a share of disposable income",
    "personal_status_sex": "Personal status and sex",
    "other_debtors": "Other debtors or guarantors",
    "present_residence": "At current address for",
    "property": "Most valuable property",
    "age": "Age (years)",
    "other_installment_plans": "Other instalment plans",
    "housing": "Housing",
    "number_credits": "Number of credits at this bank",
    "job": "Job",
    "people_liable": "People financially dependent on the applicant",
    "telephone": "Telephone",
    "foreign_worker": "Foreign worker",
}


def load_rows() -> list[dict]:
    """Read the 1,000 rows into dicts keyed by English name, values as ints."""
    lines = DATA_FILE.read_text(encoding="ascii").split("\n")
    header = lines[0].split()   # the German abbreviations, in file order
    # Each line is whitespace-separated integers, one per column.
    rows = []
    for line in lines[1:]:
        if line.strip():   # the file ends with an empty line
            values = [int(v) for v in line.split()]
            rows.append({COLUMNS[h]: v for h, v in zip(header, values)})
    return rows


def vary(row: dict, rng: random.Random) -> dict:
    """A new applicant close to a real one: same profile, amount within 10%.

    Without this, the lab would send the same 1,000 applications over and
    over, and every score would repeat exactly.
    """
    new = dict(row)   # a copy: the dataset itself is never changed
    low, high = NUMERIC["amount"]
    new["amount"] = min(high, max(low, round(row["amount"] * rng.uniform(0.9, 1.1))))
    return new


def to_answers(row: dict) -> dict:
    """The web form's answers for one row: options as printed, numbers as typed."""
    answers = {}
    for field in FEATURES:
        # A coded field is sent as the label the applicant ticked.
        answers[field] = LABELS[field][row[field]] if field in LABELS else row[field]
    return answers
