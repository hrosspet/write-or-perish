# Backend Dockerfile for Write or Perish
# Supports both Flask API server and Celery worker

# The image's Python: the one the lock is made for
# (scripts/refresh_dependency_lock.sh PYTHON_VERSION).
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim

# Install system dependencies including ffmpeg for audio processing
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libpq-dev \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy the lock first for better layer caching
COPY requirements.lock.txt .

# Install exactly the locked packages: --require-hashes refuses a file whose
# hash is not in the lock, and a dependency the lock does not list
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --require-hashes -r requirements.lock.txt

# Copy application code into backend/ to match the project-root import layout
# (from backend.X import Y requires backend/ to exist as a package)
COPY . ./backend/

# Flask CLI discovery (needed for flask db upgrade etc.)
ENV FLASK_APP=backend.app

# Create data directory for volume mounts (must exist before chown)
RUN mkdir -p /app/data

# Create non-root user for security
RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

# Expose port for Flask/Gunicorn
EXPOSE 5010

# Default command (can be overridden in docker-compose)
# Using gevent workers for async SSE support (long-lived streaming connections)
CMD ["gunicorn", "--bind", "0.0.0.0:5010", "--workers", "4", "-k", "gevent", "--timeout", "900", "backend.app:app"]
