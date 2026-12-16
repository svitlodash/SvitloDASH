FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SVITLO_DATA_DIR=/app/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static
COPY bezsvitla_api.py emergency_api.py telegram_gpv.py serve.py ./
COPY data/seed ./data/seed

RUN mkdir -p /app/data

EXPOSE 5678

CMD ["python", "serve.py", "5678"]
