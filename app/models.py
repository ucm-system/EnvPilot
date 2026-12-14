"""
ORM 模型定义（SQLAlchemy 2.0 风格）

模型清单：
- Pool               资源池
- Machine            机器（服务器）
- EnvConfig          环境配置（CUDA / Driver / CANN / Python / PyTorch / 环境变量）
- HealthCheckRecord  健康检查记录
- Task               任务（机器信息采集 / 健康检查 / 环境搭建 / 环境初始化 / 故障修复）
"""
from datetime import datetime
from typing import Optional, List

from sqlalchemy import String, Text, Integer, ForeignKey, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

# ---------------------------------------------------------------------------
# 状态 / 枚举常量（供业务代码与模板共享）
# ---------------------------------------------------------------------------

# 机器状态（warning：巡检仅有提醒级问题时置为警告）
MACHINE_STATUS = {"normal": "正常", "warning": "警告", "abnormal": "异常", "unknown": "未检测"}
# 任务状态
TASK_STATUS = {"pending": "等待执行", "running": "执行中", "success": "执行成功", "failed": "执行失败"}
# 任务类型（一期固定五种）
TASK_TYPES = ["collect", "health", "setup", "init", "repair"]
# 架构 / 环境类型
ARCHES = ["x86_64", "ARM64"]
ENV_TYPES = ["CUDA", "Ascend", "通用"]


class Pool(Base):
    """资源池"""
    __tablename__ = "pools"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, comment="资源池名称")
    description: Mapped[str] = mapped_column(Text, default="", comment="描述")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    machines: Mapped[List["Machine"]] = relationship(back_populates="pool")

    @property
    def machine_count(self) -> int:
        return len(self.machines)


class Machine(Base):
    """机器（服务器台账）"""
    __tablename__ = "machines"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    hostname: Mapped[str] = mapped_column(String(64), unique=True, comment="主机名称")
    ip: Mapped[str] = mapped_column(String(64), comment="IP 地址")
    cpu: Mapped[str] = mapped_column(String(64), default="", comment="CPU 规格，如 16C / 鲲鹏920")
    memory: Mapped[str] = mapped_column(String(64), default="", comment="内存，如 64G")
    arch: Mapped[str] = mapped_column(String(16), default="x86_64", comment="架构 x86_64 / ARM64")
    env_type: Mapped[str] = mapped_column(String(16), default="通用", comment="环境类型 CUDA / Ascend / 通用")
    os_info: Mapped[str] = mapped_column(String(128), default="", comment="操作系统")
    hardware_info: Mapped[str] = mapped_column(Text, default="", comment="硬件信息，如 GPU/NPU 卡型")
    # 状态由健康检查驱动：normal / warning / abnormal / unknown，新增机器默认未检测
    status: Mapped[str] = mapped_column(String(16), default="unknown", comment="状态")
    pool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("pools.id"), nullable=True, comment="所属资源池")
    # SSH 连接配置：填写用户名+密码后，健康检查与机器信息采集走真实 SSH 执行；
    # 留空则仅做 TCP 端口连通性真实检测，其余检查项为模拟。
    # 注意：内网测试平台一期明文存储密码；生产环境建议改用密钥并加密存储。
    ssh_port: Mapped[int] = mapped_column(Integer, default=22, comment="SSH 端口")
    ssh_username: Mapped[str] = mapped_column(String(64), default="", comment="SSH 用户名")
    ssh_password: Mapped[str] = mapped_column(String(128), default="", comment="SSH 密码")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)

    pool: Mapped[Optional["Pool"]] = relationship(back_populates="machines")


class EnvConfig(Base):
    """环境配置（绑定到机器或资源池，一期仅存储展示，不下发）"""
    __tablename__ = "env_configs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), comment="配置名称")
    cuda_version: Mapped[str] = mapped_column(String(32), default="", comment="CUDA 版本")
    driver_version: Mapped[str] = mapped_column(String(32), default="", comment="驱动版本")
    cann_version: Mapped[str] = mapped_column(String(32), default="", comment="CANN 版本（Ascend）")
    python_version: Mapped[str] = mapped_column(String(32), default="", comment="Python 版本")
    pytorch_version: Mapped[str] = mapped_column(String(32), default="", comment="PyTorch 版本")
    env_vars: Mapped[str] = mapped_column(Text, default="", comment="环境变量，每行一个 KEY=VALUE")
    # 绑定对象类型：machine / pool；两者都可为空（未绑定）
    target_type: Mapped[str] = mapped_column(String(16), default="", comment="绑定类型 machine / pool / 空")
    machine_id: Mapped[Optional[int]] = mapped_column(ForeignKey("machines.id"), nullable=True)
    pool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("pools.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    machine: Mapped[Optional["Machine"]] = relationship()
    pool: Mapped[Optional["Pool"]] = relationship()


class HealthCheckRecord(Base):
    """健康检查记录（一期为模拟结果）"""
    __tablename__ = "health_checks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id"), comment="被检查机器")
    check_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, comment="检查时间")
    # normal / abnormal
    result: Mapped[str] = mapped_column(String(16), comment="检查结果")
    reason: Mapped[str] = mapped_column(Text, default="", comment="异常原因（正常时为空）")
    # JSON 字符串，元素形如 {"item": "CPU 使用率", "status": "normal", "msg": "23%"}
    detail: Mapped[str] = mapped_column(Text, default="", comment="检查项明细（JSON）")

    machine: Mapped["Machine"] = relationship()


class Task(Base):
    """任务（一期全部模拟执行，日志为模拟输出）"""
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), comment="任务名称")
    # collect / health / setup / init / repair
    task_type: Mapped[str] = mapped_column(String(16), comment="任务类型")
    # 执行子类型（EnvPreCheck 能力）：network / mirror / docker / k8s / driver_* / flow_control ...
    # 为空表示该任务类型无子类型细分（collect / health 等）
    task_kind: Mapped[str] = mapped_column(String(32), default="", comment="执行子类型")
    # 子类型参数（JSON 字符串，如 {"install_mode": "online", "flow_vendor": "mlnx"}）
    params: Mapped[str] = mapped_column(Text, default="", comment="子类型参数（JSON）")
    # machine / pool
    target_type: Mapped[str] = mapped_column(String(16), comment="执行目标类型")
    machine_id: Mapped[Optional[int]] = mapped_column(ForeignKey("machines.id"), nullable=True)
    pool_id: Mapped[Optional[int]] = mapped_column(ForeignKey("pools.id"), nullable=True)
    # pending / running / success / failed
    status: Mapped[str] = mapped_column(String(16), default="pending", comment="任务状态")
    log: Mapped[str] = mapped_column(Text, default="", comment="执行日志（追加写入）")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    machine: Mapped[Optional["Machine"]] = relationship()
    pool: Mapped[Optional["Pool"]] = relationship()

    # 便于展示的目标名称（不落库，快照在日志里）
    def target_label(self) -> str:
        if self.target_type == "machine" and self.machine:
            return f"{self.machine.hostname}（{self.machine.ip}）"
        if self.target_type == "pool" and self.pool:
            return f"资源池 {self.pool.name}"
        return "目标已删除"

    def kind_label(self) -> str:
        """执行子类型的中文名称（无子类型返回空串）"""
        if not self.task_kind:
            return ""
        from app.task_kinds import get_kind
        kind = get_kind(self.task_kind)
        return kind["label"] if kind else self.task_kind

    def param_dict(self) -> dict:
        """解析子类型参数为 dict"""
        import json
        if not self.params:
            return {}
        try:
            value = json.loads(self.params)
            return value if isinstance(value, dict) else {}
        except (ValueError, TypeError):
            return {}
