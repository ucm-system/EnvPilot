"""
Jinja2 模板公共配置：单例 Jinja2Templates + 全局标签字典 + 常用过滤器
"""
import json
from datetime import datetime

from fastapi.templating import Jinja2Templates

from app.models import (
    MACHINE_STATUS, TASK_STATUS, TASK_TYPES,
)
from app import task_kinds as tk

TEMPLATES_DIR = None  # 由 main.py 在导入时设置，见下方 import 逻辑

import os

_BASE = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(_BASE, "templates"))

# 生产环境关闭模板自动重载：每次渲染不再检查模板文件改动时间，降低渲染开销
# （如需热改模板调试，临时改回 True 并重启即可）
templates.env.auto_reload = False

# ---------------------------------------------------------------------------
# 模板全局字典：状态/类型 -> 中文标签 / Bootstrap 徽章颜色
# ---------------------------------------------------------------------------
templates.env.globals.update({
    "MACHINE_STATUS": MACHINE_STATUS,
    "MACHINE_STATUS_CLASS": {"normal": "success", "warning": "warning", "abnormal": "danger", "unknown": "secondary"},
    "TASK_STATUS": TASK_STATUS,
    "TASK_STATUS_CLASS": {"pending": "secondary", "running": "primary", "success": "success", "failed": "danger"},
    "TASK_TYPES": TASK_TYPES,
    "TASK_TYPE_LABELS": {
        "collect": "机器信息采集",
        "health": "健康检查",
        "setup": "环境搭建",
        "init": "环境初始化",
        "repair": "故障修复",
    },
    "CHECK_RESULT_LABELS": {"normal": "正常", "warning": "警告", "abnormal": "异常"},
    "CHECK_RESULT_CLASS": {"normal": "success", "warning": "warning", "abnormal": "danger"},
    # 巡检明细项状态（含警告级：内存/磁盘/Docker/网卡驱动等提醒项）
    "ITEM_STATUS_CLASS": {"normal": "success", "warning": "warning", "abnormal": "danger"},
    "ITEM_STATUS_LABELS": {"normal": "正常", "warning": "警告", "abnormal": "异常"},
    # 任务执行结果明细状态（result_json.items[].status）
    "RESULT_ITEM_CLASS": {"success": "success", "normal": "success", "warning": "warning",
                          "abnormal": "danger", "failed": "danger", "skipped": "secondary"},
    "RESULT_ITEM_LABELS": {"success": "成功", "normal": "正常", "warning": "警告",
                           "abnormal": "异常", "failed": "失败", "skipped": "跳过"},
    "ARCH_LABELS": {"x86_64": "x86_64", "ARM64": "ARM64"},
    "TARGET_TYPE_LABELS": {"machine": "单台机器", "pool": "整个资源池"},
    # 执行子类型（EnvPreCheck 能力）
    "TASK_KINDS": tk.TASK_KINDS,
    "TASK_KIND_LABELS": {k: v["label"] for k, v in tk.TASK_KINDS.items()},
    "KINDS_BY_TASK_TYPE": tk.KINDS_BY_TASK_TYPE,
    "has_kinds": lambda t: bool(tk.KINDS_BY_TASK_TYPE.get(t)),
})


# ---------------------------------------------------------------------------
# 常用过滤器
# ---------------------------------------------------------------------------
def fmt_dt(value) -> str:
    """datetime -> 'YYYY-MM-DD HH:MM:SS'，空值返回 '-'"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return "-"


def from_json(text: str):
    """JSON 字符串 -> Python 对象，失败返回空列表"""
    if not text:
        return []
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return []


def nl2br(text: str) -> str:
    """环境变量等文本按行拆分为列表，便于模板循环展示"""
    if not text:
        return []
    return [line for line in text.splitlines() if line.strip()]


templates.env.filters["fmt_dt"] = fmt_dt
templates.env.filters["from_json"] = from_json
templates.env.filters["nl2br"] = nl2br


def render(request, name: str, context: dict):
    """统一渲染入口，自动注入 request 与默认上下文"""
    context.setdefault("request", request)
    return templates.TemplateResponse(request, name, context)
