"""
任务执行器

模式说明：
- 机器信息采集 / 健康检查任务：
  * 目标机器已配置 SSH 用户名+密码 -> 真实执行（paramiko 采集，结果回写台账/巡检记录）
  * 未配置凭据或 SSH 失败 -> 模拟执行（日志中明确标注），与一期行为一致
- 环境搭建 / 环境初始化 / 故障修复：按执行子类型远程执行真实运维脚本（内置修复为通用排查+服务重启）

工作方式：
1. 任务创建后状态为 pending（等待执行）
2. 调用 start_task(task_id) 在后台线程执行：
   状态 pending -> running -> success / failed，日志逐行追加写入 task.log
3. 页面通过 /tasks/{id}/status 轮询获取最新状态与日志

二期扩展点（重要）：
- run_real_script(task, target_ip) 为预留接口，使用 subprocess 调用 scripts/ 目录下的
  真实运维脚本（环境搭建 / 初始化 / 故障修复等），接入后页面与状态流转无需改动
"""
import json
import random
import threading
import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app import models

# 模拟失败概率（仅模拟模式使用，让“执行失败”状态可演示；真实模式由执行结果决定）
SIMULATE_FAIL_RATE = 0.15

# 各任务类型的模拟日志步骤（{target} 会被替换为目标名称）
SIMULATED_STEPS = {
    "collect": [
        "连接目标机器 {target}（SSH，模拟）...",
        "采集操作系统信息：Linux 5.15.0",
        "采集 CPU / 内存信息：{cpu} / {mem}",
        "采集磁盘信息：/ 200G、/data 2T",
        "采集 GPU/NPU 信息：已识别加速卡型号",
        "采集网络信息：内网 IP 正常",
        "信息采集完成，结果已写入机器台账（模拟）",
    ],
    "health": [
        "开始健康巡检：{target}",
        "[1/5] 检查 SSH 连通性 ... 正常",
        "[2/5] 检查 CPU 使用率 ... 23%",
        "[3/5] 检查内存使用率 ... 46%",
        "[4/5] 检查磁盘使用率 ... /: 62%",
        "[5/5] 检查环境关键组件（驱动/运行时）... 正常",
        "巡检完成，结果已记录（模拟）",
    ],
    "setup": [
        "检查基础依赖 ...",
        "下载安装包（模拟）：driver / runtime ...",
        "安装驱动与运行时 ...",
        "配置环境变量 ...",
        "验证安装 ... OK",
        "环境搭建完成（模拟）",
    ],
    "init": [
        "初始化目录结构 /data/{hostname} ...",
        "创建运行用户并授权 ...",
        "安装 Python 虚拟环境 ...",
        "写入环境变量 /etc/profile.d/envpilot.sh ...",
        "初始化完成（模拟）",
    ],
    "repair": [
        "诊断异常原因 ...",
        "尝试重启关键服务（模拟）...",
        "清理异常进程与残留锁 ...",
        "校验服务状态 ... 已恢复",
        "修复完成，建议重新巡检确认（模拟）",
    ],
}


def _append_log(db: Session, task: models.Task, line: str) -> None:
    """向任务日志追加一行（带时间戳），并立即提交，保证前端轮询可见"""
    ts = datetime.now().strftime("%H:%M:%S")
    task.log = (task.log or "") + f"[{ts}] {line}\n"
    db.commit()


def _describe_task(task: models.Task) -> str:
    """生成日志中展示的目标描述"""
    if task.target_type == "machine" and task.machine:
        m = task.machine
        return f"{m.hostname}({m.ip})，CPU {m.cpu or '-'}，内存 {m.memory or '-'}"
    if task.target_type == "pool" and task.pool:
        return f"资源池「{task.pool.name}」内 {len(task.pool.machines)} 台机器"
    return "未知目标"


def run_real_script(task: models.Task, target_ip: str):
    """
    【二期扩展点】真实调用外部运维脚本（环境搭建 / 初始化 / 修复类）。

    现已接入：通过 remote_exec 以 SSH 方式把 scripts/ 下对应目录推送到目标机执行，
    实时回传日志。具体脚本目录由任务的执行子类型（task_kind）+ 目标机架构决定。

    实际执行入口见 _run_script_kind()；本函数保留为兼容占位。

    返回:
        (exit_code, stdout, stderr)
    """
    raise NotImplementedError("请使用 _run_script_kind() 执行具体子类型脚本")


def _run_task(task_id: int) -> None:
    """后台线程入口（独立数据库会话）"""
    db: Session = SessionLocal()
    try:
        task = db.get(models.Task, task_id)
        if task is None:
            return
        task.status = "running"
        task.started_at = datetime.now()
        _append_log(db, task, f"任务开始执行，目标：{_describe_task(task)}")

        # 机器信息采集：目标机器具备 SSH 凭据时走真实采集
        if task.task_type == "collect" and task.machine and _real_available(task.machine):
            _append_log(db, task, "采集模式：真实 SSH 采集（paramiko）")
            if not _run_real_collect(db, task):
                _append_log(db, task, "真实采集失败，自动降级为模拟采集")
                _run_simulated(db, task)
            else:
                task.status = "success"
                task.finished_at = datetime.now()
                _append_log(db, task, "任务执行成功（真实 SSH 采集）")
        elif task.task_type in ("init", "setup", "repair"):
            # 环境初始化 / 环境搭建 / 故障修复：走真实脚本远程执行
            if not task.task_kind and task.task_type == "repair":
                # 兼容未带子类型的修复任务（如巡检页一键修复）：默认通用排查修复
                task.task_kind = "repair_check"
                db.commit()
            ok = _run_script_kind(db, task)
            task.status = "success" if ok else "failed"
            task.finished_at = datetime.now()
            _append_log(db, task, "任务执行成功（真实脚本执行）" if ok
                        else "任务执行失败（详见上方日志）")
        elif task.task_type == "health":
            # 健康检查任务：统一走真实 SSH 巡检（不再走模拟分支）
            _run_health_task(db, task)
        else:
            _run_simulated(db, task)
    except Exception as exc:  # 兜底：任何异常都把任务置为失败，避免任务卡在“执行中”
        try:
            db.rollback()
            task = db.get(models.Task, task_id)
            if task:
                ts = datetime.now().strftime("%H:%M:%S")
                task.status = "failed"
                task.finished_at = datetime.now()
                task.log = (task.log or "") + f"[{ts}] 执行异常：{exc}\n"
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


def _real_available(machine: models.Machine) -> bool:
    from app.real_check import real_check_available
    return real_check_available(machine)


def _run_real_collect(db: Session, task: models.Task) -> bool:
    """真实采集机器信息并回写台账，返回是否成功"""
    from app.real_check import real_collect

    machine = task.machine
    ok, updates, logs = real_collect(machine)
    for line in logs:
        time.sleep(0.3)  # 让日志有节奏地出现
        _append_log(db, task, line)
    if not ok:
        return False
    machine.os_info = updates.get("os_info") or machine.os_info
    machine.cpu = updates.get("cpu") or machine.cpu
    machine.memory = updates.get("memory") or machine.memory
    machine.arch = updates.get("arch") or machine.arch
    machine.hardware_info = updates.get("hardware_info") or machine.hardware_info
    db.commit()
    _append_log(db, task, f"机器 {machine.hostname} 台账已按真实采集结果更新")
    return True


def _run_simulated(db: Session, task: models.Task) -> None:
    """模拟执行流程（一期逻辑，SSH 不可用/未配置时使用）"""
    target_desc = _describe_task(task)
    _append_log(db, task, "提示：模拟执行，未真实连接服务器（配置 SSH 凭据后采集/巡检走真实模式）")

    steps = SIMULATED_STEPS.get(task.task_type, ["执行中 ..."])
    for step in steps:
        time.sleep(random.uniform(0.4, 1.0))  # 模拟真实执行耗时
        line = (step
                .replace("{target}", target_desc)
                .replace("{cpu}", task.machine.cpu if task.machine and task.machine.cpu else "-")
                .replace("{mem}", task.machine.memory if task.machine and task.machine.memory else "-")
                .replace("{hostname}", task.machine.hostname if task.machine else "-"))
        _append_log(db, task, line)

    # ---------------------------------------------------------------
    # 二期扩展点：在此替换为真实脚本调用，例如
    #   code, out, err = run_real_script(task, task.machine.ip)
    #   failed = code != 0
    #   _append_log(db, task, out)
    # ---------------------------------------------------------------
    failed = random.random() < SIMULATE_FAIL_RATE  # 模拟随机失败

    task.finished_at = datetime.now()
    if failed:
        task.status = "failed"
        _append_log(db, task, "执行失败：脚本退出码 1 —— 模拟故障（二期由真实脚本退出码决定）")
    else:
        task.status = "success"
        _append_log(db, task, "任务执行成功（模拟）")

    # 任务成功后的联动（模拟）：
    if not failed and task.task_type == "repair" and task.machine:
        task.machine.status = "normal"  # 修复成功后机器恢复正常
        _append_log(db, task, f"机器 {task.machine.hostname} 状态已置为「正常」，可重新巡检确认")
        db.commit()
    if not failed and task.task_type == "collect" and task.machine:
        m = task.machine
        if not m.os_info:
            m.os_info = "Ubuntu 22.04 LTS（模拟采集）"
        if not m.hardware_info:
            m.hardware_info = ("NVIDIA T4 x2" if m.env_type == "CUDA"
                               else "Atlas 300I Duo" if m.env_type == "Ascend" else "无加速卡")
        _append_log(db, task, f"机器 {m.hostname} 信息已更新（模拟采集结果）")
        db.commit()
    if not failed and task.task_type == "health":
        # 巡检任务：巡检基于 SSH，未配置凭据的机器跳过并记录日志
        from app.health_sim import run_machine_check
        from app.real_check import real_check_available
        machines = []
        if task.target_type == "machine" and task.machine:
            machines = [task.machine]
        elif task.target_type == "pool" and task.pool:
            machines = list(task.pool.machines)
        for m in machines:
            if not real_check_available(m):
                _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 凭据（巡检基于 SSH 执行）")
                continue
            record = run_machine_check(db, m)
            if record is None:
                continue
            _append_log(db, task, f"开始巡检 {m.hostname} ...")
            items = json.loads(record.detail) if record.detail else []
            for idx, item in enumerate(items, 1):
                _append_log(db, task, f"  [{idx}] {item['item']}：{item['msg']}")
            summary = next((it for it in items if it.get("item") == "巡检总结"), None)
            if summary:
                _append_log(db, task, f"巡检总结：{summary['msg']}")
            _append_log(db, task, f"巡检落库：{m.hostname} -> {'正常' if record.result == 'normal' else '异常'}")
        _append_log(db, task, "健康检查结果已写入巡检记录")


def _resolve_targets(task: models.Task) -> list:
    """解析任务目标机器列表：单机或整个资源池内的机器"""
    machines = []
    if task.target_type == "machine" and task.machine:
        machines = [task.machine]
    elif task.target_type == "pool" and task.pool:
        machines = list(task.pool.machines)
    return machines


def _task_params(task: models.Task) -> dict:
    """读取任务参数（JSON 解析为 dict）"""
    try:
        pd = task.param_dict()
    except Exception:
        pd = {}
    return pd or {}


def _run_script_kind(db: Session, task: models.Task) -> bool:
    """
    执行「环境搭建 / 环境初始化 / 故障修复」类真实任务。

    - 逐台目标机执行（资源池目标会遍历池内所有机器）
    - 每台机器：推送脚本 → 执行 → 实时日志
    - 全部成功返回 True；任一台失败返回 False

    目标是「先记录失败不中断」，保证资源池内一台失败不影响其它机器执行。
    """
    from app import task_kinds as tk
    from app import remote_exec as rex

    kind_key = task.task_kind
    kind = tk.get_kind(kind_key)
    if kind is None:
        _append_log(db, task, f"执行失败：未知的执行子类型「{kind_key}」")
        return False

    machines = _resolve_targets(task)
    if not machines:
        _append_log(db, task, "执行失败：未解析到目标机器（目标可能已被删除）")
        return False

    _append_log(db, task, f"执行子类型：{kind['label']}（{kind['description']}）")
    _append_log(db, task, f"目标机器共 {len(machines)} 台，开始逐台执行")
    if kind.get("note"):
        _append_log(db, task, f"提示：{kind['note']}")

    # 预检：架构 / 环境类型 / SSH 凭据 / 脚本目录
    runnable = []
    for m in machines:
        err = tk.check_compatibility(kind_key, m)
        if err:
            _append_log(db, task, f"跳过 {m.hostname}：{err}")
            continue
        if not (m.ssh_username and m.ssh_password):
            _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 用户名/密码（真实执行必需）")
            continue
        runnable.append(m)

    if not runnable:
        _append_log(db, task, "执行失败：没有可执行的目标机器（请检查架构/环境类型/SSH 凭据）")
        return False

    _append_log(db, task, f"实际执行 {len(runnable)} 台：{'、'.join(m.hostname for m in runnable)}")
    _append_log(db, task, "")

    all_ok = True
    failed_hosts = []
    for idx, machine in enumerate(runnable, 1):
        prefix = f"[{idx}/{len(runnable)}] {machine.hostname}"
        _append_log(db, task, f"================ {prefix} 开始执行 ================")

        def _log(line: str, _p=prefix):
            _append_log(db, task, f"{_p} | {line}")

        try:
            if kind.get("is_builtin"):
                # 内置排查实现（repair_check）
                code, summary = rex.run_builtin_diagnose(machine, on_log=_log)
            else:
                command = tk.resolve_command(kind_key)
                if not command:
                    raise RuntimeError(f"子类型「{kind['label']}」未配置脚本子命令")
                code, summary = rex.run_script_on_machine(
                    machine=machine,
                    command=command,
                    arch=tk.normalize_arch(machine.arch),
                    extra_args=tk.build_script_args(kind_key, _task_params(task)),
                    on_log=_log,
                    sudo=(machine.ssh_username or "").strip() != "root",
                )
        except Exception as exc:
            _append_log(db, task, f"{prefix} 执行异常：{exc}")
            all_ok = False
            failed_hosts.append(machine.hostname)
            continue

        if code == 0:
            _append_log(db, task, f"{prefix} 执行成功（{summary}）")
        else:
            _append_log(db, task, f"{prefix} 执行失败（{summary}）")
            all_ok = False
            failed_hosts.append(machine.hostname)
        _append_log(db, task, "")

    # 汇总
    ok_count = len(runnable) - len(failed_hosts)
    _append_log(db, task, f"================ 执行汇总：成功 {ok_count} 台，失败 {len(failed_hosts)} 台 ================")
    if failed_hosts:
        _append_log(db, task, f"失败机器：{'、'.join(failed_hosts)}（详见上方各机日志）")

    # 任务成功后的联动：修复类任务成功后需重新巡检确认，不直接改状态（避免假数据）
    if all_ok and task.task_type == "repair":
        _append_log(db, task, "提示：修复任务已完成，建议对目标机重新执行「健康检查」确认实际状态")

    return all_ok


def _run_health_task(db: Session, task: models.Task) -> None:
    """
    健康检查任务（真实 SSH 巡检）。

    修复一期缺陷：原实现先以 15% 概率随机判定失败，失败即跳过巡检，
    导致健康检查任务结果不可信。此处直接执行真实巡检，不再引入随机失败。
    """
    from app.health_sim import run_machine_check
    from app.real_check import real_check_available

    machines = _resolve_targets(task)
    if not machines:
        task.status = "failed"
        task.finished_at = datetime.now()
        _append_log(db, task, "执行失败：未解析到目标机器")
        return

    ready = [m for m in machines if real_check_available(m)]
    skipped = [m for m in machines if not real_check_available(m)]
    for m in skipped:
        _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 凭据（巡检基于 SSH 执行）")

    if not ready:
        task.status = "failed"
        task.finished_at = datetime.now()
        _append_log(db, task, "执行失败：所有目标机器均未配置 SSH 凭据")
        return

    abnormal = 0
    for idx, m in enumerate(ready, 1):
        _append_log(db, task, f"[{idx}/{len(ready)}] 开始巡检 {m.hostname}（{m.ip}）...")
        try:
            record = run_machine_check(db, m)
        except Exception as exc:
            _append_log(db, task, f"  {m.hostname} 巡检异常：{exc}")
            abnormal += 1
            continue
        if record is None:
            _append_log(db, task, f"  {m.hostname} 未生成巡检记录（凭据缺失）")
            continue
        try:
            items = json.loads(record.detail) if record.detail else []
        except (ValueError, TypeError):
            items = []
        for i, item in enumerate(items, 1):
            _append_log(db, task, f"  [{i}] {item.get('item')}：{item.get('msg')}")
        _append_log(db, task, f"  巡检结果：{'正常' if record.result == 'normal' else '异常'}"
                              f"{(' —— ' + record.reason) if record.reason else ''}")
        if record.result != "normal":
            abnormal += 1

    ok = len(ready) - abnormal
    task.status = "success"
    task.finished_at = datetime.now()
    _append_log(db, task, f"巡检完成：{ok} 台正常，{abnormal} 台异常"
                          f"{('，跳过 ' + str(len(skipped)) + ' 台') if skipped else ''}")
    _append_log(db, task, "健康检查结果已写入巡检记录")


def start_task(task_id: int) -> None:
    """启动后台线程执行任务（非阻塞，立即返回）"""
    thread = threading.Thread(target=_run_task, args=(task_id,), daemon=True, name=f"task-{task_id}")
    thread.start()
