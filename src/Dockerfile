# syntax=docker/dockerfile:1
# NikonDock — 尼康相机照片导入飞牛 NAS
# 多架构: linux/amd64 + linux/arm64

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

RUN apt-get update && apt-get install -y --no-install-recommends \
        libimage-exiftool-perl \
        libmtp-common \
        mtp-tools \
        sg3-utils \
        usbutils \
        udisks2 \
        dbus \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY server/requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

COPY server/main.py /app/server/main.py
COPY static/ /app/static/

ENV NIKONDOCK_PORT=8080
EXPOSE 8080

# 健康检查
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${NIKONDOCK_PORT}/api/health || exit 1

CMD ["python", "/app/server/main.py"]