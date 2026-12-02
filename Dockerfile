FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY config/ config/
COPY prompts/ prompts/
COPY data/ data/
COPY scripts/make_fake_abs_reply.py scripts/
COPY env_check.py .

# Run as non-root; the API key is NOT baked into the image — pass it at runtime with --env-file .env
RUN useradd --create-home appuser && mkdir -p /app/output && chown appuser /app/output
USER appuser

ENTRYPOINT ["python", "-m", "onboarding.main"]
CMD ["--help"]
