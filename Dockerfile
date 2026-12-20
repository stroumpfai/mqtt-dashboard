FROM python:3.14-alpine

# Pick up Alpine security fixes published since the base image was built.
RUN apk upgrade --no-cache

WORKDIR /app

COPY requirements.txt .
# --no-compile: skip ~39MB of .pyc files; Python compiles on first import
# instead (~1.4s slower cold start, reused on container restart).
#
# Then drop what NiceGUI pulls in but this app never uses (must stay in this
# RUN step, or the files remain in the layer):
# - uvloop, watchfiles, httptools: uvicorn[standard] extras; uvicorn falls
#   back to asyncio and h11, and auto-reload is off
# - Pygments, docutils, PyYAML: only for ui.markdown / ui.code /
#   ui.restructured_text and YAML log configs
# - browser bundles of NiceGUI elements other than echart
# Using one of these later means removing it from the list below.
RUN pip install --no-cache-dir --no-compile -r requirements.txt \
 && pip uninstall -y uvloop watchfiles httptools Pygments docutils PyYAML \
 && cd "$(python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/nicegui/elements" \
 && rm -r plotly/dist mermaid/dist codemirror/dist aggrid/dist \
          json_editor/dist scene/dist xterm/dist leaflet/dist

COPY app/ ./app/

# Run as an unprivileged user, 1000:1000 by default. Another id can be set at
# run time (docker run --user, or APP_UID / APP_GID in docker-compose.yml);
# the host folder mounted at /data must be writable by it.
# site-packages is read-only for this user, so keep compiled bytecode in a
# folder any user can write to instead (see --no-compile above).
ENV PYTHONPYCACHEPREFIX=/var/cache/pycache
RUN addgroup -g 1000 app \
 && adduser -D -H -u 1000 -G app app \
 && mkdir -p /data $PYTHONPYCACHEPREFIX \
 && chown app:app /data \
 && chmod 1777 $PYTHONPYCACHEPREFIX

ARG BUILD_TIME=unknown
ARG VERSION=dev
ENV BUILD_TIME=$BUILD_TIME
ENV VERSION=$VERSION
ENV CONFIG_PATH=/config/config.json
ENV DATA_PATH=/data/mqtt-dashboard.db

# SQLite history; mount a volume here to keep it across container rebuilds
VOLUME /data

EXPOSE 8080

USER app

CMD ["python", "app/main.py"]
