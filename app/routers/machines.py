"""
机器列表：增删改查、搜索筛选、详情页
预留扩展：批量导入、自动发现（按钮已预留，二期开放）
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app import models
from app.templating import render

router = APIRouter(prefix="/machines")


def _query_machines(db: Session, q: str, status: str, env_type: str, arch: str, pool_id: str):
    """按条件过滤机器列表（joinedload 预加载资源池，避免逐行查询）"""
    query = db.query(models.Machine).options(joinedload(models.Machine.pool))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(models.Machine.hostname.like(like), models.Machine.ip.like(like)))
    if status:
        query = query.filter(models.Machine.status == status)
    if env_type:
        query = query.filter(models.Machine.env_type == env_type)
    if arch:
        query = query.filter(models.Machine.arch == arch)
    if pool_id:
        if pool_id == "none":
            query = query.filter(models.Machine.pool_id.is_(None))
        else:
            query = query.filter(models.Machine.pool_id == int(pool_id))
    return query.order_by(models.Machine.id.desc()).all()


@router.get("")
def machine_list(request: Request, db: Session = Depends(get_db), q: str = "", status: str = "",
                 env_type: str = "", arch: str = "", pool_id: str = ""):
    machines = _query_machines(db, q, status, env_type, arch, pool_id)
    pools = db.query(models.Pool).order_by(models.Pool.id).all()
    return render(request, "machines/list.html", {
        "active": "machines",
        "machines": machines,
        "pools": pools,
        "q": q, "status": status, "env_type": env_type, "arch": arch, "pool_id": pool_id,
    })


@router.get("/new")
def machine_new(request: Request, db: Session = Depends(get_db)):
    pools = db.query(models.Pool).order_by(models.Pool.id).all()
    return render(request, "machines/form.html", {
        "active": "machines", "machine": None, "pools": pools, "error": "",
    })


def _parse_ssh_port(ssh_port: str) -> int:
    try:
        return int(ssh_port) if ssh_port and ssh_port.strip() else 22
    except ValueError:
        return 22


@router.post("/create")
def machine_create(request: Request, db: Session = Depends(get_db),
                   hostname: str = Form(...), ip: str = Form(...),
                   cpu: str = Form(""), memory: str = Form(""),
                   arch: str = Form("x86_64"), env_type: str = Form("通用"),
                   os_info: str = Form(""), hardware_info: str = Form(""),
                   pool_id: str = Form(""),
                   ssh_port: str = Form("22"), ssh_username: str = Form(""), ssh_password: str = Form("")):
    error = _validate(db, hostname, ip, machine_id=None)
    if error:
        pools = db.query(models.Pool).order_by(models.Pool.id).all()
        return render(request, "machines/form.html", {
            "active": "machines", "machine": None, "pools": pools, "error": error,
            "form": {"hostname": hostname, "ip": ip, "cpu": cpu, "memory": memory,
                     "arch": arch, "env_type": env_type, "os_info": os_info,
                     "hardware_info": hardware_info, "pool_id": pool_id,
                     "ssh_port": ssh_port, "ssh_username": ssh_username, "ssh_password": ssh_password},
        })
    machine = models.Machine(
        hostname=hostname.strip(), ip=ip.strip(), cpu=cpu.strip(), memory=memory.strip(),
        arch=arch, env_type=env_type, os_info=os_info.strip(), hardware_info=hardware_info.strip(),
        pool_id=int(pool_id) if pool_id else None,
        ssh_port=_parse_ssh_port(ssh_port), ssh_username=ssh_username.strip(),
        ssh_password=ssh_password.strip(),
        status="unknown",  # 新机器默认“未检测”，由健康检查更新状态
    )
    db.add(machine)
    db.commit()
    return RedirectResponse("/machines?msg=机器%20" + machine.hostname + "%20新增成功", status_code=303)


@router.get("/{machine_id}")
def machine_detail(machine_id: int, request: Request, db: Session = Depends(get_db)):
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/machines?err=机器不存在", status_code=303)
    records = (
        db.query(models.HealthCheckRecord)
        .filter(models.HealthCheckRecord.machine_id == machine_id)
        .order_by(models.HealthCheckRecord.check_time.desc(), models.HealthCheckRecord.id.desc())
        .limit(20).all()
    )
    # 绑定配置：直接绑定该机器 + 绑定其所属资源池的配置
    configs = db.query(models.EnvConfig).filter(models.EnvConfig.machine_id == machine_id).all()
    if machine.pool_id:
        pool_configs = db.query(models.EnvConfig).filter(
            models.EnvConfig.pool_id == machine.pool_id).all()
        configs = configs + pool_configs
    pools = db.query(models.Pool).order_by(models.Pool.id).all()
    return render(request, "machines/detail.html", {
        "active": "machines", "machine": machine, "records": records,
        "configs": configs, "pools": pools,
    })


@router.get("/{machine_id}/edit")
def machine_edit(machine_id: int, request: Request, db: Session = Depends(get_db)):
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/machines?err=机器不存在", status_code=303)
    pools = db.query(models.Pool).order_by(models.Pool.id).all()
    return render(request, "machines/form.html", {
        "active": "machines", "machine": machine, "pools": pools, "error": "",
    })


@router.post("/{machine_id}/update")
def machine_update(machine_id: int, request: Request, db: Session = Depends(get_db),
                   hostname: str = Form(...), ip: str = Form(...),
                   cpu: str = Form(""), memory: str = Form(""),
                   arch: str = Form("x86_64"), env_type: str = Form("通用"),
                   os_info: str = Form(""), hardware_info: str = Form(""),
                   pool_id: str = Form(""),
                   ssh_port: str = Form("22"), ssh_username: str = Form(""), ssh_password: str = Form("")):
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/machines?err=机器不存在", status_code=303)
    error = _validate(db, hostname, ip, machine_id=machine_id)
    if error:
        pools = db.query(models.Pool).order_by(models.Pool.id).all()
        return render(request, "machines/form.html", {
            "active": "machines", "machine": machine, "pools": pools, "error": error,
            "form": {"hostname": hostname, "ip": ip, "cpu": cpu, "memory": memory,
                     "arch": arch, "env_type": env_type, "os_info": os_info,
                     "hardware_info": hardware_info, "pool_id": pool_id,
                     "ssh_port": ssh_port, "ssh_username": ssh_username, "ssh_password": ssh_password},
        })
    machine.hostname = hostname.strip()
    machine.ip = ip.strip()
    machine.cpu = cpu.strip()
    machine.memory = memory.strip()
    machine.arch = arch
    machine.env_type = env_type
    machine.os_info = os_info.strip()
    machine.hardware_info = hardware_info.strip()
    machine.pool_id = int(pool_id) if pool_id else None
    machine.ssh_port = _parse_ssh_port(ssh_port)
    machine.ssh_username = ssh_username.strip()
    machine.ssh_password = ssh_password.strip()
    db.commit()
    return RedirectResponse("/machines?msg=机器信息已更新", status_code=303)


@router.post("/{machine_id}/test-connection")
def machine_test_connection(machine_id: int, request: Request, db: Session = Depends(get_db)):
    """连通性测试：真实检测 TCP 端口，已配置凭据时同时验证 SSH 登录"""
    from urllib.parse import quote
    from app.real_check import test_ssh_connection

    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/machines?err=机器不存在", status_code=303)
    ok, msg = test_ssh_connection(machine)
    if ok:
        return RedirectResponse(f"/machines/{machine_id}?msg=" + quote(f"连接测试通过：{msg}"), status_code=303)
    return RedirectResponse(f"/machines/{machine_id}?err=" + quote(f"连接测试失败：{msg}"), status_code=303)


@router.post("/{machine_id}/delete")
def machine_delete(machine_id: int, request: Request, db: Session = Depends(get_db)):
    machine = db.get(models.Machine, machine_id)
    if machine is None:
        return RedirectResponse("/machines?err=机器不存在", status_code=303)
    # 级联清理：巡检记录删除；绑定到该机器的配置解除绑定；任务保留但目标置空
    db.query(models.HealthCheckRecord).filter(
        models.HealthCheckRecord.machine_id == machine_id).delete()
    db.query(models.EnvConfig).filter(models.EnvConfig.machine_id == machine_id).update(
        {"machine_id": None, "target_type": ""})
    db.query(models.Task).filter(models.Task.machine_id == machine_id).update(
        {"machine_id": None})
    db.delete(machine)
    db.commit()
    return RedirectResponse("/machines?msg=机器已删除", status_code=303)


def _validate(db: Session, hostname: str, ip: str, machine_id=None) -> str:
    """表单校验：必填项 + 主机名唯一"""
    if not hostname.strip() or not ip.strip():
        return "主机名称与 IP 地址为必填项"
    exists = db.query(models.Machine).filter(models.Machine.hostname == hostname.strip()).first()
    if exists and (machine_id is None or exists.id != machine_id):
        return f"主机名称 {hostname} 已存在"
    return ""

