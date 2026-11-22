# The data: South German Credit

`SouthGermanCredit.asc` and `codetable.txt` are the files of the **South German
Credit** dataset, unchanged:

> South German Credit [Dataset]. (2020). UCI Machine Learning Repository.
> https://doi.org/10.24432/C5QG88

Licensed under **Creative Commons Attribution 4.0 International (CC BY 4.0)**.
Downloaded from the UCI Machine Learning Repository (University of
California, Irvine) on 2026-11-05.

- 1,000 loan applications, 20 fields each, and the outcome `kredit`
  (`credit_risk`): 700 good, 300 bad.
- UCI publishes it as a correction of the older *Statlog (German Credit Data)*,
  whose coding information it describes as containing "severe errors".
- What UCI's page says about where the rows come from, in its own words:
  "Data from 1973 to 1975. Stratified sample from actual credits with bad
  credits heavily oversampled." The amount is the "result of monotonic
  transformation; actual data and type of transformation unknown".
- And about the combined `personal_status_sex` field: "sex cannot be
  recovered from the variable, because male singles and female non-singles
  are coded with the same code (2); female widows cannot be easily
  classified".

## What the lab does with it

- **Each application the lab receives is one row, with the amount varied by up
  to 10%** (`lab/data.py`, `vary`), written out as the text of an application
  form (`render_document`).
- **Amounts are shown in euros. They are Deutsche Mark in the data.** The
  lab relabels the currency and does not convert it.
- **Two models are trained on it when the image is built** (`lab/train.py`).
- **The outcome column never reaches the platform.** Only the load generator
  reads it, to decide whether an approved loan is repaid.

Some of the fields are sensitive (`personal_status_sex`, `age`,
`foreign_worker`). Lesson 3 comes back to what that means for the model built
on them.
