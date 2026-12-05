# -*- coding: utf-8 -*-
"""本地无 Docker 时的启动入口：python wsgi.py
容器内使用 gunicorn app:create_app()，不经过此文件。"""
from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
