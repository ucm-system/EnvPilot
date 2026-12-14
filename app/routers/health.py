"""
健康检查：
- 列表展示所有机器健康状态（正常 / 异常 / 未检测）与最近巡检记录
- 手动触发健康检查（一期模拟执行，结果由 health_sim 生成）
- 异常机器提供【故障修复】按钮 -> 创建故障修复任务（模拟执行）
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy.orm import Session, joinedload

from app.database import get_db, SessionLocal
from app import models
from app.templating import render
from app.health_sim import run_machine_check
from app.real_check import real_check_available
from app.executor import start_task

router = APIRouter(prefix="/health")


def _build_health_view(db: Session, q: str, status: str):
    """机器健康状态列表 + 每台机器的最近一次巡检记录"""
    query = db.query(models.Machine).options(joinedload(models.Machine.pool))
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter((models.Machine.hostname.like(like)) | (models.Machine.ip.like(like)))
    if status:
        query = query.filter(models.Machine.status == status)
    machines = query.order_by(models.Machine.id).all()

    # 最近一次巡检记录（按机器分组取最新一条）
    latest = {}
    for rec in (db.query(models.HealthCheckRecord)
                .order_by(models.HealthCheckRecord.check_time.desc(),
                          models.HealthCheckRecord.id.desc()).all()):
        if rec.machine_id not in latest:
            latest[rec.machine_id] = rec
    return machines, latest


@router.get("")
def health_page(request: Request, db: Session = Depends(get_db), q: str = "", status: str = ""):
    machines, latest = _build_health_view(db, q, status)
    records = (
        db.query(models.HealthCheckRecord)
        .order_by(models.HealthCheckRecord.check_time.desc(), models.HealthCheckRecord.id.desc())
        .limit(20).all()
    )
    abnormal_count = db.query(models.Machine).filter(models.Machine.status == "abnormal").count()
    warning_count = db.query(models.Machine).filter(models.Machine.status == "warning").count()
    return render(request, "health/list.html", {
        "active": "health", "machines": machines, "latest": latest,
        "records": records, "abnormal_count": abnormal_count, "warning_count": warning_count,
        "q": q, "status": status,
    })


@router.post("/check/{machine_id}")
def check_one(machine_id: int, request: Request, db: Session = Depends(get_db)):
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/health?err=机器不存在", status_code=303)
    # 巡检基于 SSH 执行：未配置凭据的机器直接拦截并提示
    if not real_check_available(machine):
        return RedirectResponse(
            "/health?err=" + quote(f"巡检基于 SSH 执行：请先为 {machine.hostname} 配置 SSH 用户名与密码（机器列表 → 编辑）"),
            status_code=303)
    record = run_machine_check(db, machine)
    if record is None:
        return RedirectResponse("/health?err=" + quote("巡检基于 SSH 执行：请先配置 SSH 用户名与密码"), status_code=303)
    if record.result == "normal":
        return RedirectResponse("/health?msg=" + quote(f"{machine.hostname} 真实巡检完成：正常"), status_code=303)
    return RedirectResponse("/health?err=" + quote(f"{machine.hostname} 真实巡检完成：异常 —— {record.reason}"), status_code=303)


@router.post("/check-all")
def check_all(request: Request, db: Session = Depends(get_db)):
    machines = db.query(models.Machine).all()
    if not machines:
        return RedirectResponse("/health?err=暂无机器，请先在机器列表中新增", status_code=303)
    # 巡检基于 SSH：只巡检已配置凭据的机器，其余跳过
    ready = [m for m in machines if real_check_available(m)]
    skipped = len(machines) - len(ready)
    if not ready:
        return RedirectResponse(
            "/health?err=" + quote("所有机器均未配置 SSH 凭据，无法巡检。请先在机器编辑页填写 SSH 用户名与密码"),
            status_code=303)

    def _worker(machine_id: int):
        """独立会话并行巡检：总耗时约等于最慢一台，而非串行累加（卡顿主因之一）"""
        session = SessionLocal()
        try:
            m = session.get(models.Machine, machine_id)
            rec = run_machine_check(session, m)
            return rec.result if rec else None
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=min(5, len(ready))) as pool:
        results = list(pool.map(_worker, [m.id for m in ready]))

    ok = results.count("normal")
    bad = len(results) - ok
    msg = f"真实巡检完成：{ok} 台正常，{bad} 台异常"
    if skipped:
        msg += f"，跳过 {skipped} 台未配置 SSH 凭据的机器"
    return RedirectResponse("/health?msg=" + quote(msg), status_code=303)


@router.post("/repair/{machine_id}")
def quick_repair(machine_id: int, request: Request, db: Session = Depends(get_db)):
    """异常机器一键创建故障修复任务（自动触发模拟执行），跑完后可重新巡检"""
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/health?err=机器不存在", status_code=303)
    task = models.Task(
        name=f"故障修复 - {machine.hostname}",
        task_type="repair",
        task_kind="repair_check",
        target_type="machine",
        machine_id=machine.id,
        status="pending",
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    start_task(task.id)  # 自动触发执行
    return RedirectResponse(f"/tasks/{task.id}?msg=" + quote("故障修复任务已创建并开始执行"), status_code=303)
