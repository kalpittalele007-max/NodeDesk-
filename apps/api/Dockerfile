FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY migrations ./migrations

# The container never runs as root: uvicorn, the migrations and the storage
# directory all run as this user.
RUN useradd --create-home --uid 10001 nodedesk \
    && mkdir -p /app/storage \
    && chown -R nodedesk:nodedesk /app
USER nodedesk

EXPOSE 8000
# $PORT is set by the platform (Render, Railway, Fly); 8000 is the local default.
# The entrypoint applies pending migrations when RUN_MIGRATIONS=1, then starts uvicorn.
CMD ["sh", "scripts/entrypoint.sh"]
