"""
任务管理：
- 任务类型固定 5 类：机器信息采集、健康检查、环境搭建、环境初始化、故障修复
- 环境搭建 / 环境初始化 / 故障修复 支持「执行子类型」（EnvPreCheck 能力接入）：
    环境初始化 → 网络配置 / 镜像源配置 / Docker 安装 / K8S 节点初始化
    环境搭建   → Mellanox / Ascend / 1823 / NVIDIA 驱动、流控配置
    故障修复   → 通用故障排查与修复
- 任务状态：等待执行 -> 执行中 -> 执行成功 / 执行失败
- 新建任务（选择类型 + 子类型 + 目标：单台机器 / 整个资源池）、触发任务、查看日志
- 带子类型的任务通过 SSH 推送 scripts/envpilot.sh 真实执行（见 app/executor.py）
"""
import json

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from urllib.parse import quote
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app import models
from app import task_kinds as tk
from app.templating import render, templates
from app.executor import start_task

router = APIRouter(prefix="/tasks")


def _form_context(db: Session, **extra) -> dict:
    """构造新建任务表单的上下文（含子类型定义）"""
    machines = db.query(models.Machine).order_by(models.Machine.hostname).all()
    pools = db.query(models.Pool).order_by(models.Pool.name).all()
    ctx = {
        "active": "tasks", "machines": machines, "pools": pools,
        "pre_machine_id": 0, "pre_pool_id": 0, "error": "",
        "kinds_by_type": {t: tk.kinds_for_task_type(t) for t in models.TASK_TYPES},
    }
    ctx.update(extra)
    return ctx


@router.get("")
def task_list(request: Request, db: Session = Depends(get_db), q: str = "",
              task_type: str = "", status: str = "", task_kind: str = ""):
    query = db.query(models.Task).options(
        joinedload(models.Task.machine), joinedload(models.Task.pool))
    if q.strip():
        query = query.filter(models.Task.name.like(f"%{q.strip()}%"))
    if task_type:
        query = query.filter(models.Task.task_type == task_type)
    if task_kind:
        query = query.filter(models.Task.task_kind == task_kind)
    if status:
        query = query.filter(models.Task.status == status)
    tasks = query.order_by(models.Task.id.desc()).limit(200).all()
    return render(request, "tasks/list.html", {
        "active": "tasks", "tasks": tasks, "q": q, "task_type": task_type,
        "status": status, "task_kind": task_kind,
        "all_kinds": [k for k in tk.TASK_KINDS.values() if not k.get("is_builtin") or True],
        "kinds_by_type": {t: tk.kinds_for_task_type(t) for t in models.TASK_TYPES},
    })


@router.get("/new")
def task_new(request: Request, db: Session = Depends(get_db),
             machine_id: int = 0, pool_id: int = 0, task_type: str = "", kind: str = ""):
    return render(request, "tasks/form.html", _form_context(
        db, pre_machine_id=machine_id, pre_pool_id=pool_id,
        pre_task_type=task_type, pre_kind=kind,
    ))


@router.post("/create")
async def task_create(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    name = str(form.get("name", "") or "")
    task_type = str(form.get("task_type", "") or "")
    task_kind = str(form.get("task_kind", "") or "")
    target_type = str(form.get("target_type", "machine") or "machine")
    machine_id = str(form.get("machine_id", "") or "")
    pool_id = str(form.get("pool_id", "") or "")

    def fail(msg):
        return render(request, "tasks/form.html", _form_context(
            db, pre_machine_id=machine_id, pre_pool_id=pool_id,
            pre_task_type=task_type, pre_kind=task_kind, error=msg,
        ))

    if task_type not in models.TASK_TYPES:
        return fail("任务类型不合法")
    if target_type not in ("machine", "pool"):
        return fail("执行目标类型不合法")
    if target_type == "machine" and not machine_id:
        return fail("请选择执行目标机器")
    if target_type == "pool" and not pool_id:
        return fail("请选择执行目标资源池")

    machine = db.get(models.Machine, int(machine_id)) if machine_id else None
    pool = db.get(models.Pool, int(pool_id)) if pool_id else None
    if target_type == "machine" and machine is None:
        return fail("目标机器不存在")
    if target_type == "pool" and pool is None:
        return fail("目标资源池不存在")

    # ---------------- 执行子类型校验 ----------------
    task_kind = (task_kind or "").strip()
    kind_def = None
    params = {}
    if task_kind:
        kind_def = tk.get_kind(task_kind)
        if kind_def is None:
            return fail("执行子类型不合法")
        if kind_def["task_type"] != task_type:
            return fail(f"子类型「{kind_def['label']}」不属于任务类型「{task_type}」")

        # 按注册表声明的参数动态收集（参数名直接对应脚本 --选项）
        for spec in kind_def.get("params") or []:
            pname = spec["name"]
            raw = str(form.get(pname, "") or "").strip()
            if not raw:
                default = spec.get("default", "")
                raw = str(default or "").strip()
                if not raw:
                    continue
            # 下拉类型校验取值合法性
            if spec.get("type") == "select":
                allowed = [o[0] for o in spec.get("options") or []]
                if raw not in allowed:
                    return fail(f"「{spec['label']}」取值不合法：{raw}")
            params[pname] = raw

        # 目标机器兼容性预检（单机任务直接拦截；资源池任务在执行时逐台判断）
        if machine is not None:
            err = tk.check_compatibility(task_kind, machine)
            if err:
                return fail(err)
    elif task_type in ("init", "setup", "repair"):
        # 这三类任务已全部改为真实脚本执行，必须选择子类型
        return fail(f"「{templates.env.globals['TASK_TYPE_LABELS'][task_type]}」"
                    f"需要选择具体执行子类型")

    type_label = templates.env.globals["TASK_TYPE_LABELS"][task_type]
    if not name.strip():
        # 自动生成默认任务名：子类型 - 目标
        target_name = machine.hostname if machine else (pool.name if pool else "")
        head = kind_def["label"] if kind_def else type_label
        name = f"{head} - {target_name}"

    task = models.Task(
        name=name.strip(), task_type=task_type,
        task_kind=task_kind, params=json.dumps(params, ensure_ascii=False) if params else "",
        target_type=target_type,
        machine_id=machine.id if machine else None,
        pool_id=pool.id if pool else None,
        status="pending",
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return RedirectResponse(f"/tasks/{task.id}?msg=" + quote("任务已创建，请点击「触发执行」"), status_code=303)


@router.get("/{task_id}")
def task_detail(task_id: int, request: Request, db: Session = Depends(get_db)):
    task = db.get(models.Task, task_id)
    if task is None:
        return RedirectResponse("/tasks?err=任务不存在", status_code=303)
    return render(request, "tasks/detail.html", {
        "active": "tasks", "task": task,
        "kind": tk.get_kind(task.task_kind) if task.task_kind else None,
    })


@router.get("/{task_id}/status")
def task_status(task_id: int, request: Request, db: Session = Depends(get_db)):
    """JSON 接口：任务详情页轮询获取最新状态与日志"""
    task = db.get(models.Task, task_id)
    if task is None:
        return {"error": "not found"}
    return {
        "id": task.id,
        "status": task.status,
        "status_label": templates.env.globals["TASK_STATUS"][task.status],
        "log": task.log or "",
        "started_at": task.started_at.strftime("%Y-%m-%d %H:%M:%S") if task.started_at else "",
        "finished_at": task.finished_at.strftime("%Y-%m-%d %H:%M:%S") if task.finished_at else "",
    }


@router.post("/{task_id}/trigger")
def task_trigger(task_id: int, request: Request, db: Session = Depends(get_db)):
    """触发任务：等待执行的任务开始执行；已结束的任务重置后重新执行"""
    task = db.get(models.Task, task_id)
    if task is None:
        return RedirectResponse("/tasks?err=任务不存在", status_code=303)
    if task.status == "running":
        return RedirectResponse(f"/tasks/{task_id}?err=" + quote("任务正在执行中，请勿重复触发"), status_code=303)
    if task.status != "pending":
        # 重新执行：重置状态与日志
        task.status = "pending"
        task.log = ""
        task.started_at = None
        task.finished_at = None
        db.commit()
    start_task(task.id)
    return RedirectResponse(f"/tasks/{task_id}?msg=" + quote("任务已触发执行"), status_code=303)


@router.post("/{task_id}/delete")
def task_delete(task_id: int, request: Request, db: Session = Depends(get_db)):
    task = db.get(models.Task, task_id)
    if task:
        if task.status == "running":
            return RedirectResponse("/tasks?err=" + quote("任务执行中，无法删除"), status_code=303)
        db.delete(task)
        db.commit()
    return RedirectResponse("/tasks?msg=任务已删除", status_code=303)
