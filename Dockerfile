FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SVITLO_DATA_DIR=/app/data

WORKDIR /app

COPY оновлення/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY оновлення/app ./app
COPY оновлення/static ./static
COPY оновлення/bezsvitla_api.py оновлення/emergency_api.py оновлення/telegram_gpv.py оновлення/serve.py ./
COPY оновлення/data/seed ./data/seed

RUN mkdir -p /app/data

EXPOSE 5678

CMD ["python", "serve.py", "5678"]
