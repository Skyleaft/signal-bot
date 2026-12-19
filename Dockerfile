FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

# Install dependencies first for better layer caching
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Copy application source
COPY src/ ./src/

# Run as non-root user
RUN mkdir -p /app/data && useradd --create-home --shell /bin/bash botuser && chown -R botuser:botuser /app
USER botuser

CMD ["python", "-m", "src.bot"]
