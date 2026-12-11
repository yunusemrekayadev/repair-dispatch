FROM python:3.14-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && adduser --system --group --no-create-home --uid 10001 dispatch
COPY . .
RUN REPAIR_SECRET_KEY=collectstatic-only-placeholder-secret python manage.py collectstatic --noinput
USER 10001
EXPOSE 8000
CMD ["gunicorn", "repair_dispatch.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "30", "--access-logfile", "-"]
