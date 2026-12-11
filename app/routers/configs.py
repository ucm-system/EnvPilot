"""
环境配置：新增、编辑、删除；配置绑定到机器或资源池
一期仅做信息存储与展示，不实现配置下发 / 同步
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app import models
from app.templating import render

router = APIRouter(prefix="/configs")


def _binding_label(config: models.EnvConfig, db: Session) -> str:
    """生成绑定对象展示文案"""
    if config.target_type == "machine" and config.machine_id:
        m = db.get(models.Machine, config.machine_id)
        if m:
            return f"机器：{m.hostname}"
    if config.target_type == "pool" and config.pool_id:
        p = db.get(models.Pool, config.pool_id)
        if p:
            return f"资源池：{p.name}"
    return "未绑定"


@router.get("")
def config_list(request: Request, db: Session = Depends(get_db), q: str = ""):
    query = db.query(models.EnvConfig).options(
        joinedload(models.EnvConfig.machine), joinedload(models.EnvConfig.pool))
    if q.strip():
        query = query.filter(models.EnvConfig.name.like(f"%{q.strip()}%"))
    configs = query.order_by(models.EnvConfig.id.desc()).all()
    # 预先计算绑定对象文案，模板直接使用
    bindings = {c.id: _binding_label(c, db) for c in configs}
    return render(request, "configs/list.html", {
        "active": "configs", "configs": configs, "bindings": bindings, "q": q,
    })


@router.get("/new")
def config_new(request: Request, db: Session = Depends(get_db)):
    machines = db.query(models.Machine).order_by(models.Machine.hostname).all()
    pools = db.query(models.Pool).order_by(models.Pool.name).all()
    return render(request, "configs/form.html", {
        "active": "configs", "config": None, "machines": machines, "pools": pools, "error": "",
    })


@router.post("/create")
def config_create(request: Request, db: Session = Depends(get_db),
                  name: str = Form(...),
                  cuda_version: str = Form(""), driver_version: str = Form(""),
                  cann_version: str = Form(""), python_version: str = Form(""),
                  pytorch_version: str = Form(""), env_vars: str = Form(""),
                  target_type: str = Form(""), machine_id: str = Form(""), pool_id: str = Form("")):
    if not name.strip():
        machines = db.query(models.Machine).order_by(models.Machine.hostname).all()
        pools = db.query(models.Pool).order_by(models.Pool.name).all()
        return render(request, "configs/form.html", {
            "active": "configs", "config": None, "machines": machines, "pools": pools,
            "error": "配置名称为必填项",
        })
    machine_id_val = int(machine_id) if (target_type == "machine" and machine_id) else None
    pool_id_val = int(pool_id) if (target_type == "pool" and pool_id) else None
    config = models.EnvConfig(
        name=name.strip(), cuda_version=cuda_version.strip(), driver_version=driver_version.strip(),
        cann_version=cann_version.strip(), python_version=python_version.strip(),
        pytorch_version=pytorch_version.strip(), env_vars=env_vars.strip(),
        target_type=target_type if target_type in ("machine", "pool") else "",
        machine_id=machine_id_val, pool_id=pool_id_val,
    )
    db.add(config)
    db.commit()
    return RedirectResponse("/configs?msg=环境配置已创建", status_code=303)


@router.get("/{config_id}/edit")
def config_edit(config_id: int, request: Request, db: Session = Depends(get_db)):
    config = db.get(models.EnvConfig, config_id)
    if config is None:
        return RedirectResponse("/configs?err=配置不存在", status_code=303)
    machines = db.query(models.Machine).order_by(models.Machine.hostname).all()
    pools = db.query(models.Pool).order_by(models.Pool.name).all()
    return render(request, "configs/form.html", {
        "active": "configs", "config": config, "machines": machines, "pools": pools, "error": "",
    })


@router.post("/{config_id}/update")
def config_update(config_id: int, request: Request, db: Session = Depends(get_db),
                  name: str = Form(...),
                  cuda_version: str = Form(""), driver_version: str = Form(""),
                  cann_version: str = Form(""), python_version: str = Form(""),
                  pytorch_version: str = Form(""), env_vars: str = Form(""),
                  target_type: str = Form(""), machine_id: str = Form(""), pool_id: str = Form("")):
    config = db.get(models.EnvConfig, config_id)
    if config is None:
        return RedirectResponse("/configs?err=配置不存在", status_code=303)
    if not name.strip():
        machines = db.query(models.Machine).order_by(models.Machine.hostname).all()
        pools = db.query(models.Pool).order_by(models.Pool.name).all()
        return render(request, "configs/form.html", {
            "active": "configs", "config": config, "machines": machines, "pools": pools,
            "error": "配置名称为必填项",
        })
    config.name = name.strip()
    config.cuda_version = cuda_version.strip()
    config.driver_version = driver_version.strip()
    config.cann_version = cann_version.strip()
    config.python_version = python_version.strip()
    config.pytorch_version = pytorch_version.strip()
    config.env_vars = env_vars.strip()
    config.target_type = target_type if target_type in ("machine", "pool") else ""
    config.machine_id = int(machine_id) if (target_type == "machine" and machine_id) else None
    config.pool_id = int(pool_id) if (target_type == "pool" and pool_id) else None
    db.commit()
    return RedirectResponse("/configs?msg=环境配置已更新", status_code=303)


@router.post("/{config_id}/delete")
def config_delete(config_id: int, request: Request, db: Session = Depends(get_db)):
    config = db.get(models.EnvConfig, config_id)
    if config:
        db.delete(config)
        db.commit()
    return RedirectResponse("/configs?msg=环境配置已删除", status_code=303)
