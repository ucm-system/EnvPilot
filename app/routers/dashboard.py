"""
环境总览（首页）
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app import models
from app.templating import render

router = APIRouter()


@router.get("/")
def dashboard(request: Request, db: Session = Depends(get_db)):
    total = db.query(models.Machine).count()
    normal = db.query(models.Machine).filter(models.Machine.status == "normal").count()
    warning = db.query(models.Machine).filter(models.Machine.status == "warning").count()
    abnormal = db.query(models.Machine).filter(models.Machine.status == "abnormal").count()
    unknown = total - normal - warning - abnormal
    pool_count = db.query(models.Pool).count()

    recent_checks = (
        db.query(models.HealthCheckRecord)
        .options(joinedload(models.HealthCheckRecord.machine))
        .order_by(models.HealthCheckRecord.check_time.desc())
        .limit(5).all()
    )
    recent_tasks = (
        db.query(models.Task)
        .options(joinedload(models.Task.machine), joinedload(models.Task.pool))
        .order_by(models.Task.created_at.desc(), models.Task.id.desc())
        .limit(5).all()
    )
    abnormal_machines = (
        db.query(models.Machine)
        .options(joinedload(models.Machine.pool))
        .filter(models.Machine.status.in_(["abnormal", "warning"]))
        .order_by(models.Machine.id.desc())
        .all()
    )

    return render(request, "dashboard.html", {
        "active": "dashboard",
        "total": total,
        "normal": normal,
        "warning": warning,
        "abnormal": abnormal,
        "unknown": unknown,
        "pool_count": pool_count,
        "recent_checks": recent_checks,
        "recent_tasks": recent_tasks,
        "abnormal_machines": abnormal_machines,
    })

