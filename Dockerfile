FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TRACERAG_DATA_DIR=/var/lib/tracerag TRACERAG_MODEL_DIR=/opt/tracerag-models
ARG DEBIAN_MIRROR=https://mirrors.aliyun.com
ARG PYPI_MIRROR=https://mirrors.aliyun.com/pypi/simple/
RUN sed -i -E "s|https?://deb.debian.org/|${DEBIAN_MIRROR}/|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 -o Acquire::https::Timeout=30 update \
    && apt-get -o Acquire::Retries=3 -o Acquire::https::Timeout=30 install -y --no-install-recommends libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 tracerag \
    && install -d -o tracerag -g tracerag /var/lib/tracerag /opt/tracerag-models
WORKDIR /app
COPY requirements-server.txt ./
RUN python -m pip install --disable-pip-version-check --index-url "${PYPI_MIRROR}" \
    --timeout 90 --retries 4 --no-cache-dir -r requirements-server.txt && python -m pip check
COPY rag_studio/ ./rag_studio/
COPY setup_models.py README.md ./
USER tracerag
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=3).close()"]
ENTRYPOINT ["python", "-m", "rag_studio.server"]
CMD ["serve"]
