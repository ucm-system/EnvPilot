"""
资源池：创建、编辑、删除；机器加入 / 移出；池内机器与健康状态查看
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app import models
from app.templating import render

router = APIRouter(prefix="/pools")


@router.get("")
def pool_list(request: Request, db: Session = Depends(get_db), q: str = ""):
    query = db.query(models.Pool).options(selectinload(models.Pool.machines))
    if q.strip():
        query = query.filter(models.Pool.name.like(f"%{q.strip()}%"))
    pools = query.order_by(models.Pool.id).all()
    return render(request, "pools/list.html", {
        "active": "pools", "pools": pools, "q": q,
    })


@router.get("/new")
def pool_new(request: Request, db: Session = Depends(get_db)):
    return render(request, "pools/form.html", {
        "active": "pools", "pool": None, "error": "",
    })


@router.post("/create")
def pool_create(request: Request, db: Session = Depends(get_db),
                name: str = Form(...), description: str = Form("")):
    if not name.strip():
        return render(request, "pools/form.html", {
            "active": "pools", "pool": None, "error": "资源池名称为必填项",
        })
    exists = db.query(models.Pool).filter(models.Pool.name == name.strip()).first()
    if exists:
        return render(request, "pools/form.html", {
            "active": "pools", "pool": None, "error": f"资源池名称 {name} 已存在",
        })
    pool = models.Pool(name=name.strip(), description=description.strip())
    db.add(pool)
    db.commit()
    return RedirectResponse("/pools?msg=资源池创建成功", status_code=303)


@router.get("/{pool_id}")
def pool_detail(pool_id: int, request: Request, db: Session = Depends(get_db)):
    pool = db.get(models.Pool, pool_id)
    if pool is None:
        return RedirectResponse("/pools?err=资源池不存在", status_code=303)
    # 可加入的机器：不属于任何资源池的机器 + 属于其他资源池的机器（允许移动）
    candidates = db.query(models.Machine).order_by(models.Machine.id).all()
    configs = db.query(models.EnvConfig).filter(models.EnvConfig.pool_id == pool_id).all()
    return render(request, "pools/detail.html", {
        "active": "pools", "pool": pool, "candidates": candidates, "configs": configs,
    })


@router.get("/{pool_id}/edit")
def pool_edit(pool_id: int, request: Request, db: Session = Depends(get_db)):
    pool = db.get(models.Pool, pool_id)
    if pool is None:
        return RedirectResponse("/pools?err=资源池不存在", status_code=303)
    return render(request, "pools/form.html", {
        "active": "pools", "pool": pool, "error": "",
    })


@router.post("/{pool_id}/update")
def pool_update(pool_id: int, request: Request, db: Session = Depends(get_db),
                name: str = Form(...), description: str = Form("")):
    pool = db.get(models.Pool, pool_id)
    if pool is None:
        return RedirectResponse("/pools?err=资源池不存在", status_code=303)
    if not name.strip():
        return render(request, "pools/form.html", {
            "active": "pools", "pool": pool, "error": "资源池名称为必填项",
        })
    exists = db.query(models.Pool).filter(models.Pool.name == name.strip()).first()
    if exists and exists.id != pool_id:
        return render(request, "pools/form.html", {
            "active": "pools", "pool": pool, "error": f"资源池名称 {name} 已存在",
        })
    pool.name = name.strip()
    pool.description = description.strip()
    db.commit()
    return RedirectResponse("/pools?msg=资源池已更新", status_code=303)


@router.post("/{pool_id}/delete")
def pool_delete(pool_id: int, request: Request, db: Session = Depends(get_db)):
    pool = db.get(models.Pool, pool_id)
    if pool is None:
        return RedirectResponse("/pools?err=资源池不存在", status_code=303)
    # 池内机器移出（不删除机器）；绑定到池的配置解除绑定
    db.query(models.Machine).filter(models.Machine.pool_id == pool_id).update({"pool_id": None})
    db.query(models.EnvConfig).filter(models.EnvConfig.pool_id == pool_id).update(
        {"pool_id": None, "target_type": ""})
    db.query(models.Task).filter(models.Task.pool_id == pool_id).update({"pool_id": None})
    db.delete(pool)
    db.commit()
    return RedirectResponse("/pools?msg=资源池已删除", status_code=303)


@router.post("/{pool_id}/members")
def pool_add_machine(pool_id: int, request: Request, db: Session = Depends(get_db),
                     machine_id: int = Form(...)):
    pool = db.get(models.Pool, pool_id)
    machine = db.get(models.Machine, machine_id)
    if pool is None or machine is None:
        return RedirectResponse("/pools?err=资源池或机器不存在", status_code=303)
    machine.pool_id = pool_id
    db.commit()
    return RedirectResponse(f"/pools/{pool_id}?msg=机器%20{machine.hostname}%20已加入资源池", status_code=303)


@router.post("/{pool_id}/members/{machine_id}/remove")
def pool_remove_machine(pool_id: int, machine_id: int, request: Request,
                        db: Session = Depends(get_db)):
    machine = db.get(models.Machine, machine_id)
    if machine:
        machine.pool_id = None
        db.commit()
    return RedirectResponse(f"/pools/{pool_id}?msg=机器已移出资源池", status_code=303)
