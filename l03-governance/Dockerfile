# One image for every Python service of the lab: the gateway, the decider,
# the scorer, the nightly job and the load generator. Each container runs a
# different command from compose.yaml.
FROM python:3.12-slim

WORKDIR /app

# Dependencies first: this layer is rebuilt only when requirements.txt
# changes, not on every code edit.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The data and the code.
COPY data/ data/
COPY lab/ lab/

# Train both models into /app/models now, so they are part of the image and
# every container scores with exactly the same models.
RUN python -m lab.train

# Print logs at once instead of buffering them, so `docker compose logs`
# shows what is happening now.
ENV PYTHONUNBUFFERED=1
# One thread per process for the models' maths. Scoring 21 rows at a time
# gains nothing from a thread pool, and an unlimited one took 15 CPU cores
# for one script (measured 2026-11-19).
ENV OMP_NUM_THREADS=1
