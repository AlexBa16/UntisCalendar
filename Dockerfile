FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY untis_gcal_sync ./untis_gcal_sync

# Run as an unprivileged user.
RUN useradd --system --uid 10001 --no-create-home app
USER app

CMD ["python", "-m", "untis_gcal_sync", "--loop"]
