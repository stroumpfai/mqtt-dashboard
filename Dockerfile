FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

ARG BUILD_TIME=unknown
ARG VERSION=dev
ENV BUILD_TIME=$BUILD_TIME
ENV VERSION=$VERSION
ENV CONFIG_PATH=/config/config.json

EXPOSE 8080

CMD ["python", "app/main.py"]
