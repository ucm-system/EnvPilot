"""
任务执行器

所有任务均真实执行：
- 机器信息采集 / 健康检查：基于 SSH 真实执行，未配置凭据的机器跳过并提示
- 环境搭建 / 环境初始化 / 故障修复：按执行子类型远程执行真实运维脚本
- 真实执行失败时任务直接标记失败，不降级模拟，避免产生假数据

工作方式：
1. 任务创建后状态为 pending（等待执行）
2. 调用 start_task(task_id) 在后台线程执行：
   状态 pending -> running -> success / failed，日志逐行追加写入 task.log
3. 页面通过 /tasks/{id}/status 轮询获取最新状态与日志
"""
import json
import threading
from datetime import datetime

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app import models


def _append_log(db: Session, task: models.Task, line: str) -> None:
    """向任务日志追加一行（带时间戳），并立即提交，保证前端轮询可见"""
    ts = datetime.now().strftime("%H:%M:%S")
    task.log = (task.log or "") + f"[{ts}] {line}\n"
    db.commit()


def _save_result(db: Session, task: models.Task, summary: str, items: list) -> None:
    """保存结构化执行结果（任务详情页「执行结果」卡片展示）"""
    task.result_json = json.dumps({"summary": summary, "items": items}, ensure_ascii=False)
    db.commit()


def _describe_task(task: models.Task) -> str:
    """生成日志中展示的目标描述"""
    if task.target_type == "machine" and task.machine:
        m = task.machine
        return f"{m.hostname}({m.ip})，CPU {m.cpu or '-'}，内存 {m.memory or '-'}"
    if task.target_type == "pool" and task.pool:
        return f"资源池「{task.pool.name}」内 {len(task.pool.machines)} 台机器"
    return "未知目标"


def _run_task(task_id: int) -> None:
    """后台线程入口（独立数据库会话）"""
    db: Session = SessionLocal()
    try:
        task = db.get(models.Task, task_id)
        if task is None:
            return
        task.status = "running"
        task.started_at = datetime.now()
        task.result_json = ""  # 重新执行时清空上次结果摘要
        _append_log(db, task, f"任务开始执行，目标：{_describe_task(task)}")

        # 机器信息采集：基于 SSH 真实采集（支持单机 / 资源池目标）
        if task.task_type == "collect":
            _run_collect_task(db, task)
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
            # 健康检查任务：统一走真实 SSH 巡检
            _run_health_task(db, task)
        else:
            task.status = "failed"
            task.finished_at = datetime.now()
            _append_log(db, task, f"执行失败：未知任务类型「{task.task_type}」")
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


def _run_collect_task(db: Session, task: models.Task) -> None:
    """机器信息采集任务：基于 SSH 真实采集并回填台账（支持单机 / 资源池目标）。

    未配置 SSH 凭据的机器跳过并提示；真实采集失败不降级模拟，避免产生假数据。
    """
    from app.real_check import real_check_available, real_collect

    machines = _resolve_targets(task)
    if not machines:
        task.status = "failed"
        task.finished_at = datetime.now()
        _append_log(db, task, "执行失败：未解析到目标机器")
        return

    ready = [m for m in machines if real_check_available(m)]
    result_items = []
    for m in machines:
        if not real_check_available(m):
            _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 用户名/密码（采集基于 SSH 执行）")
            result_items.append({"label": m.hostname, "status": "skipped", "msg": "未配置 SSH 用户名/密码"})
    if not ready:
        task.status = "failed"
        task.finished_at = datetime.now()
        _append_log(db, task, "执行失败：目标机器均未配置 SSH 凭据，无法采集")
        _save_result(db, task, f"共 {len(machines)} 台目标，全部未配置 SSH 凭据，无法采集", result_items)
        return

    ok_count, failed = 0, []
    for idx, m in enumerate(ready, 1):
        _append_log(db, task, f"[{idx}/{len(ready)}] 开始采集 {m.hostname}（{m.ip}）...")
        try:
            ok, updates, logs = real_collect(m)
        except Exception as exc:
            ok, updates, logs = False, {}, [f"采集异常：{exc}"]
        for line in logs:
            _append_log(db, task, f"  {line}")
        if ok:
            m.os_info = updates.get("os_info") or m.os_info
            m.cpu = updates.get("cpu") or m.cpu
            m.memory = updates.get("memory") or m.memory
            m.arch = updates.get("arch") or m.arch
            m.hardware_info = updates.get("hardware_info") or m.hardware_info
            ok_count += 1
            _append_log(db, task, f"  {m.hostname} 台账已按采集结果更新")
            parts = [f"{k} {v}" for k, v in
                     (("OS", updates.get("os_info")), ("CPU", updates.get("cpu")),
                      ("内存", updates.get("memory")), ("架构", updates.get("arch")),
                      ("加速卡", updates.get("hardware_info"))) if v]
            result_items.append({"label": m.hostname, "status": "success",
                                 "msg": "；".join(parts) or "采集完成"})
        else:
            failed.append(m.hostname)
            result_items.append({"label": m.hostname, "status": "failed",
                                 "msg": next((line for line in logs if "失败" in line or "异常" in line),
                                             "采集失败")})

    db.commit()
    task.status = "success" if ok_count else "failed"
    task.finished_at = datetime.now()
    _append_log(db, task, f"采集完成：成功 {ok_count} 台"
                          + (f"，失败 {len(failed)} 台（{'、'.join(failed)}）" if failed else ""))
    summary = f"共 {len(machines)} 台：成功 {ok_count} 台"
    if failed:
        summary += f"，失败 {len(failed)} 台"
    if len(result_items) > ok_count + len(failed):
        summary += f"，跳过 {len(result_items) - ok_count - len(failed)} 台"
    _save_result(db, task, summary, result_items)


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
    result_items = []
    for m in machines:
        err = tk.check_compatibility(kind_key, m)
        if err:
            _append_log(db, task, f"跳过 {m.hostname}：{err}")
            result_items.append({"label": m.hostname, "status": "skipped", "msg": err})
            continue
        if not (m.ssh_username and m.ssh_password):
            _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 用户名/密码（真实执行必需）")
            result_items.append({"label": m.hostname, "status": "skipped", "msg": "未配置 SSH 用户名/密码"})
            continue
        runnable.append(m)

    if not runnable:
        _append_log(db, task, "执行失败：没有可执行的目标机器（请检查架构/环境类型/SSH 凭据）")
        _save_result(db, task, f"共 {len(machines)} 台目标，全部被跳过", result_items)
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
            result_items.append({"label": machine.hostname, "status": "failed", "msg": f"执行异常：{exc}"})
            all_ok = False
            failed_hosts.append(machine.hostname)
            continue

        if code == 0:
            _append_log(db, task, f"{prefix} 执行成功（{summary}）")
            result_items.append({"label": machine.hostname, "status": "success", "msg": summary})
        else:
            _append_log(db, task, f"{prefix} 执行失败（{summary}）")
            result_items.append({"label": machine.hostname, "status": "failed", "msg": summary})
            all_ok = False
            failed_hosts.append(machine.hostname)
        _append_log(db, task, "")

    # 汇总
    ok_count = len(runnable) - len(failed_hosts)
    _append_log(db, task, f"================ 执行汇总：成功 {ok_count} 台，失败 {len(failed_hosts)} 台 ================")
    if failed_hosts:
        _append_log(db, task, f"失败机器：{'、'.join(failed_hosts)}（详见上方各机日志）")
    summary = f"共 {len(machines)} 台：成功 {ok_count} 台，失败 {len(failed_hosts)} 台"
    skipped_n = len(result_items) - ok_count - len(failed_hosts)
    if skipped_n:
        summary += f"，跳过 {skipped_n} 台"
    _save_result(db, task, summary, result_items)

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
    result_items = []
    for m in skipped:
        _append_log(db, task, f"跳过 {m.hostname}：未配置 SSH 凭据（巡检基于 SSH 执行）")
        result_items.append({"label": m.hostname, "status": "skipped", "msg": "未配置 SSH 凭据"})

    if not ready:
        task.status = "failed"
        task.finished_at = datetime.now()
        _append_log(db, task, "执行失败：所有目标机器均未配置 SSH 凭据")
        _save_result(db, task, f"共 {len(machines)} 台目标，全部未配置 SSH 凭据，无法巡检", result_items)
        return

    abnormal = 0
    for idx, m in enumerate(ready, 1):
        _append_log(db, task, f"[{idx}/{len(ready)}] 开始巡检 {m.hostname}（{m.ip}）...")
        try:
            record = run_machine_check(db, m)
        except Exception as exc:
            _append_log(db, task, f"  {m.hostname} 巡检异常：{exc}")
            result_items.append({"label": m.hostname, "status": "abnormal", "msg": f"巡检异常：{exc}"})
            abnormal += 1
            continue
        if record is None:
            _append_log(db, task, f"  {m.hostname} 未生成巡检记录（凭据缺失）")
            result_items.append({"label": m.hostname, "status": "skipped", "msg": "未生成巡检记录"})
            continue
        try:
            items = json.loads(record.detail) if record.detail else []
        except (ValueError, TypeError):
            items = []
        for i, item in enumerate(items, 1):
            _append_log(db, task, f"  [{i}] {item.get('item')}：{item.get('msg')}")
        _append_log(db, task, f"  巡检结果：{models.MACHINE_STATUS.get(record.result, record.result)}"
                              f"{(' —— ' + record.reason) if record.reason else ''}")
        result_items.append({"label": m.hostname, "status": record.result,
                             "msg": record.reason or "各项正常"})
        if record.result != "normal":
            abnormal += 1

    ok = len(ready) - abnormal
    task.status = "success"
    task.finished_at = datetime.now()
    _append_log(db, task, f"巡检完成：{ok} 台正常，{abnormal} 台异常或警告"
                          f"{('，跳过 ' + str(len(skipped)) + ' 台') if skipped else ''}")
    _append_log(db, task, "健康检查结果已写入巡检记录")
    normal_n = sum(1 for it in result_items if it["status"] == "normal")
    warn_n = sum(1 for it in result_items if it["status"] == "warning")
    abn_n = sum(1 for it in result_items if it["status"] == "abnormal")
    skip_n = len(result_items) - normal_n - warn_n - abn_n
    summary = f"共 {len(machines)} 台：正常 {normal_n}，警告 {warn_n}，异常 {abn_n}"
    if skip_n:
        summary += f"，跳过 {skip_n}"
    _save_result(db, task, summary, result_items)


def start_task(task_id: int) -> None:
    """启动后台线程执行任务（非阻塞，立即返回）"""
    thread = threading.Thread(target=_run_task, args=(task_id,), daemon=True, name=f"task-{task_id}")
    thread.start()
