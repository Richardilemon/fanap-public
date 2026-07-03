# Web service image. Native Render runtimes don't ship libcairo, which the
# share-card renderer (cairosvg) needs — so the web service builds from this
# Dockerfile while the cron services stay on the native python runtime.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Cairo (for cairosvg) + the brand fonts the share-cards draw with
# (FH="Liberation Sans", FM="DejaVu Sans Mono" in services/share_cards.py).
# fontconfig is needed so cairosvg can resolve those font families by name.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libcairo2 \
        libpango-1.0-0 \
        libpangocairo-1.0-0 \
        fontconfig \
        fonts-liberation \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install from the pinned lock (uv pip compile output) for reproducible builds.
COPY requirements.lock .
RUN pip install -r requirements.lock

COPY . .

# gunicorn_config.py binds 0.0.0.0:10000 (Render's default Docker port).
EXPOSE 10000
CMD ["gunicorn", "flask_app:app", "-c", "gunicorn_config.py"]
