FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt .
# --no-compile: skip ~39MB of .pyc files; Python compiles on first import
# instead (~1.4s slower cold start, reused on container restart).
RUN pip install --no-cache-dir --no-compile -r requirements.txt

COPY app/ ./app/

ARG BUILD_TIME=unknown
ARG VERSION=dev
ENV BUILD_TIME=$BUILD_TIME
ENV VERSION=$VERSION
ENV CONFIG_PATH=/config/config.json

EXPOSE 8080

CMD ["python", "app/main.py"]
