FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SVITLO_DATA_DIR=/app/data

WORKDIR /app

COPY update/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY update/app ./app
COPY update/static ./static
COPY update/bezsvitla_api.py update/emergency_api.py update/telegram_gpv.py update/serve.py ./
COPY update/data/seed ./data/seed

RUN mkdir -p /app/data

EXPOSE 5678

CMD ["python", "serve.py", "5678"]
