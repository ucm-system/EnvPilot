# EnvPilot 镜像构建
# 多架构：基础镜像 python:3.11-slim 自带 amd64 / arm64 manifest，
# 使用 buildx 构建双架构镜像：docker buildx build --platform linux/amd64,linux/arm64 -t envpilot:latest --push .
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

# tzdata 用于容器内时区（日志时间显示北京时间）
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && \
    ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone && \
    rm -rf /var/lib/apt/lists/* && rm -rf /usr/share/doc /usr/share/man

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY docs ./docs
COPY scripts ./scripts
COPY run.py .

# SQLite 数据持久化目录（部署时挂载卷，防止容器重建丢数据）
ENV ENVPILOT_DB=/app/data/envpilot.db
VOLUME ["/app/data"]

EXPOSE 8000

CMD ["python", "run.py"]
