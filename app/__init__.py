# -*- coding: utf-8 -*-
"""Flask 应用工厂。"""
import os

from flask import Flask

from . import models
from .config import Config
from .routes import bp


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    # 确保 SQLite 目录存在（容器内默认 /data，由 compose 挂载卷）
    db_path = app.config["DATABASE"]
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    models.init_app(app)
    app.register_blueprint(bp)
    return app
