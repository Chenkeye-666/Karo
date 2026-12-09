from flask_sqlalchemy import SQLAlchemy

# db 实例；建表在 app/__init__.py 的 create_app 中执行 db.create_all()（开发/测试用，生产以 schema.sql 为准）
db = SQLAlchemy()
