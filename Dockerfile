FROM python:3.13-slim

# tzdata because the hourly pass does its scheduled-event sync when it lands at
# midnight America/Chicago, read through zoneinfo from the system database.
# Without it the bot still starts but falls back to a fixed CST offset and
# drifts an hour over the summer.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Requirements first, so a code change does not reinstall the dependency layer.
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The hand-run jobs (train, careers and the rest) are inside the package, under
# ufcbot/tools, so they come along with it and run in the container that owns
# the data directory: docker exec ufc-discord-bot python -m ufcbot.tools.careers
COPY bot.py ./
COPY ufcbot ./ufcbot

# Logs go straight to `docker logs` rather than sitting in a buffer, which
# matters for a service you only ever watch through Docker.
# The database belongs on the mounted volume. The application default is
# relative, which inside this image resolves to /app/ufcbot.sqlite3 -- a path
# the next `docker rm` takes with it, along with every pick anybody has made.
# Setting it here means the trap cannot be fallen into by forgetting a line in
# .env, which is the only thing that was standing between it and happening.
#
# The dashboard summary listens on every interface the container has, which
# are only the Docker networks it is on: in a container 127.0.0.1 would be the
# container itself and nothing could read it. The deploy publishes the port to
# the machine's loopback and nowhere else.
ENV DATABASE_PATH=/app/data/ufcbot.sqlite3 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STATUS_HOST=0.0.0.0 \
    STATUS_PORT=8788

# No USER: the container writes the database, the lock, the dataset and the
# model into the bind-mounted /app/data, and running as a uid that does not
# match the directory's owner on the host would leave it unable to start.
CMD ["python", "bot.py"]
