FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY celery_app.py db.py tasks.py ./

CMD ["celery", "-A", "celery_app", "worker", "--loglevel=INFO"]
