# 手摇八音盒排孔网页
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MUSICBOX_DB=/data/musicbox.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# SQLite 数据目录，compose 中以命名卷挂载持久化
RUN mkdir -p /data

EXPOSE 8000

# 应用工厂 create_app 在 app 包内
CMD ["gunicorn", "--bind=0.0.0.0:8000", "--workers=2", "--timeout=60", "app:create_app()"]
