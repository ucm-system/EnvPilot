"""
数据库初始化模块（SQLAlchemy + SQLite）

- SQLite 文件库路径默认为项目根目录 data/envpilot.db
- 可通过环境变量 ENVPILOT_DB 覆盖（Docker / K8s 中指向挂载卷内路径，保证持久化）
"""
import os
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# 项目根目录（envpilot/）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# SQLite 数据文件路径：优先读取环境变量 ENVPILOT_DB
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DB_PATH = os.environ.get("ENVPILOT_DB") or os.path.join(DATA_DIR, "envpilot.db")

# 确保数据目录存在（容器内挂载点也可能需要）
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

# SQLite 需要关闭同线程检查（FastAPI 多线程访问）；timeout 加大写冲突等待
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
    echo=False,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _record):
    """SQLite 并发优化（卡顿主因之一：默认日志模式下，巡检/任务写库会阻塞页面读库）
    - WAL 模式：读写不互斥，巡检写库时页面浏览依然流畅
    - synchronous=NORMAL：WAL 下的推荐安全级别
    - busy_timeout：写冲突时等待而非立刻报 database is locked
    """
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """所有 ORM 模型的基类"""
    pass


def get_db() -> Generator:
    """FastAPI 依赖注入：获取数据库会话"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """自动建表 + 轻量迁移（幂等，已存在则跳过）"""
    # 必须先导入 models，确保所有表已注册到 Base.metadata
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _sqlite_migrate()


def _sqlite_migrate() -> None:
    """
    轻量列迁移：create_all 只建新表不改旧表，
    对升级前已存在的库，补充新增字段（不影响已有数据）。
    - machines：SSH 字段
    - tasks：执行子类型（task_kind）、子类型参数（params）、结构化结果（result_json）
    """
    with engine.connect() as conn:
        cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(machines)").fetchall()]
        statements = []
        if cols and "ssh_port" not in cols:
            statements.append("ALTER TABLE machines ADD COLUMN ssh_port INTEGER NOT NULL DEFAULT 22")
        if cols and "ssh_username" not in cols:
            statements.append("ALTER TABLE machines ADD COLUMN ssh_username VARCHAR(64) NOT NULL DEFAULT ''")
        if cols and "ssh_password" not in cols:
            statements.append("ALTER TABLE machines ADD COLUMN ssh_password VARCHAR(128) NOT NULL DEFAULT ''")

        # 任务表：执行子类型、子类型参数、结构化执行结果
        task_cols = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(tasks)").fetchall()]
        if task_cols and "task_kind" not in task_cols:
            statements.append("ALTER TABLE tasks ADD COLUMN task_kind VARCHAR(32) NOT NULL DEFAULT ''")
        if task_cols and "params" not in task_cols:
            statements.append("ALTER TABLE tasks ADD COLUMN params TEXT NOT NULL DEFAULT ''")
        if task_cols and "result_json" not in task_cols:
            statements.append("ALTER TABLE tasks ADD COLUMN result_json TEXT NOT NULL DEFAULT ''")

        for stmt in statements:
            conn.exec_driver_sql(stmt)
        if statements:
            conn.commit()
