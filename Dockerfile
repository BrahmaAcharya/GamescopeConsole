# Gamescope Console: the front end built with Node, served by the Python service.
# The CV pipeline checkout is MOUNTED at /cv (read-only), never copied in: the console drives that exact code.

FROM node:20-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    CONSOLE_DATA_DIR=/data CONSOLE_CV_REPO=/cv CONSOLE_STATIC_DIR=/app/frontend/dist
# git: the code push packs the mounted checkout (tracked files + uncommitted changes); libgl for OpenCV; ffmpeg for
# ffprobe: GamescopeCalib's tool reads each clip's colour tags with it (BT.709 cuts decode 4.3 grey levels off without)
RUN apt-get update && apt-get install -y --no-install-recommends git libglib2.0-0 libgl1 ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory /cv \
    && git config --system --add safe.directory /twocam
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY scripts/ scripts/
COPY --from=web /web/dist frontend/dist
RUN useradd --create-home --uid 1000 console && mkdir -p /data && chown console /data
USER console
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)"
CMD ["python", "-m", "uvicorn", "gsconsole.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
