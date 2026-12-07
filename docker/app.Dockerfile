# API + worker image (trusted control plane). Never runs repository code itself.
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git docker.io \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --create-home devpilot
WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
COPY alembic.ini ./
COPY scripts ./scripts
RUN pip install --no-cache-dir .
USER 10001
ENV PYTHONUNBUFFERED=1
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
