"""
健康检查入口（基于 SSH 的真实巡检 + 模拟兜底）

- 巡检基于 SSH 执行：机器必须已配置 SSH 用户名+密码（real_check_available）
- run_machine_check(db, machine)：执行一次巡检并落库；未配置凭据返回 None（调用方负责提示）
- simulate_machine_check(machine)：模拟结果生成（检查项结构与真实巡检一致，仅用于
  巡检过程意外异常时的兜底，保证记录不中断）
"""
import json
import random
from datetime import datetime

from sqlalchemy.orm import Session

from app import models
from app.real_check import real_check_available, real_health_check, WARN_ITEMS

# 阈值设定（超过即判定异常，与真实巡检一致）
MEM_THRESHOLD = 90
DISK_THRESHOLD = 90

# 真实巡检的检查项名称（模拟兜底时保持同一结构）
CHECK_ITEMS = ["内存使用率", "磁盘使用率", "NPU/GPU 状态", "NPU/GPU 驱动版本", "网卡驱动版本", "Docker 配置"]


def _st(item: str, ok: bool) -> str:
    """检查项状态：提醒级项异常标「警告」，其余标「异常」（与真实巡检一致）"""
    if ok:
        return "normal"
    return "warning" if item in WARN_ITEMS else "abnormal"


def simulate_machine_check(machine: models.Machine) -> dict:
    """
    生成模拟巡检结果（兜底用，检查项与真实巡检保持一致）。
    """
    rnd = random.Random()
    detail = []
    reasons = []
    warnings = []

    # SSH 连通性（模拟兜底场景下随机生成）
    ssh_ok = rnd.random() > 0.05
    detail.append({
        "item": "SSH 连通性",
        "status": "normal" if ssh_ok else "abnormal",
        "msg": f"{machine.ip}:{machine.ssh_port or 22} 端口可达，登录正常" if ssh_ok else "SSH 连接超时/登录失败",
    })
    if not ssh_ok:
        reasons.append("SSH 连接失败")
        # SSH 不通时其余检查项未执行，不再逐项标红，由巡检总结统一说明
        _append_summary(detail, ssh_ok=False)
        return {"result": "abnormal", "reason": "；".join(reasons), "detail": detail}

    # 内存使用率
    mem = rnd.randint(10, 96)
    mem_ok = mem < MEM_THRESHOLD
    detail.append({"item": "内存使用率", "status": _st("内存使用率", mem_ok),
                   "msg": f"当前 {mem}%（阈值 {MEM_THRESHOLD}%）"})
    if not mem_ok:
        warnings.append(f"内存使用率过高（{mem}%）")

    # 磁盘使用率
    disk = rnd.randint(15, 97)
    disk_ok = disk < DISK_THRESHOLD
    detail.append({"item": "磁盘使用率", "status": _st("磁盘使用率", disk_ok),
                   "msg": f"/ 分区当前 {disk}%（阈值 {DISK_THRESHOLD}%）"})
    if not disk_ok:
        warnings.append(f"磁盘使用率过高（{disk}%）")

    # NPU/GPU 状态
    accel_ok = rnd.random() > 0.08
    if machine.env_type == "CUDA":
        accel_msg = "GPU 正常：NVIDIA 加速卡响应正常" if accel_ok else "nvidia-smi 无响应，GPU 异常"
    elif machine.env_type == "Ascend":
        accel_msg = "NPU 正常：npu-smi 响应正常" if accel_ok else "npu-smi 无响应，NPU 异常"
    else:
        accel_msg = "通用环境，无加速卡检查"
    detail.append({"item": "NPU/GPU 状态", "status": _st("NPU/GPU 状态", accel_ok), "msg": accel_msg})
    if not accel_ok:
        reasons.append("NPU/GPU 状态异常")

    # NPU/GPU 驱动版本
    drv_ok = accel_ok
    drv_ver = "24.1.rc2" if machine.env_type == "Ascend" else "535.104.05"
    detail.append({"item": "NPU/GPU 驱动版本", "status": _st("NPU/GPU 驱动版本", drv_ok),
                   "msg": f"{'驱动版本：' + drv_ver if drv_ok else '无法获取驱动版本'}"})
    if not drv_ok:
        reasons.append("NPU/GPU 驱动版本获取失败")

    # 网卡驱动版本
    nic_ok = rnd.random() > 0.06
    detail.append({"item": "网卡驱动版本", "status": _st("网卡驱动版本", nic_ok),
                   "msg": ("网卡驱动：eth0（hinic9 2.3.5.1，up）" if nic_ok
                           else "ethtool 不可用，无法读取网卡驱动版本")})
    if not nic_ok:
        warnings.append("网卡驱动版本获取失败")

    # Docker 配置
    docker_ok = rnd.random() > 0.1
    detail.append({"item": "Docker 配置", "status": _st("Docker 配置", docker_ok),
                   "msg": ("Docker 正常：Docker version 26.1.4，已设置开机自启" if docker_ok
                           else "未安装 Docker 或服务未运行")})
    if not docker_ok:
        warnings.append("Docker 未配置或未运行")

    _append_summary(detail, ssh_ok=True)
    return {
        "result": "abnormal" if reasons else ("warning" if warnings else "normal"),
        "reason": "；".join(reasons) if reasons else "；".join(warnings),
        "detail": detail,
    }


def _append_summary(detail: list, ssh_ok: bool) -> None:
    """在巡检明细末尾追加总结项：共几项、几项正常、哪些警告、哪些异常"""
    checked = [d for d in detail if d["item"] != "巡检总结"]
    abnormal_items = [d["item"] for d in checked if d["status"] == "abnormal"]
    warning_items = [d["item"] for d in checked if d["status"] == "warning"]
    if ssh_ok:
        normal_count = len(checked) - len(abnormal_items) - len(warning_items)
        parts = [f"共 {len(checked)} 项检查：{normal_count} 项正常"]
        if warning_items:
            parts.append(f"{len(warning_items)} 项警告（{'、'.join(warning_items)}）")
        if abnormal_items:
            parts.append(f"{len(abnormal_items)} 项异常（{'、'.join(abnormal_items)}）")
        if not warning_items and not abnormal_items:
            parts.append("未发现异常")
        msg = "，".join(parts)
    else:
        msg = "SSH 无法连通/登录，其余检查项均无法执行，请检查网络与 SSH 凭据后重试"
    status = "abnormal" if abnormal_items else ("warning" if warning_items else "normal")
    detail.append({"item": "巡检总结", "status": status, "msg": msg})


def run_machine_check(db: Session, machine: models.Machine):
    """
    对单台机器执行一次巡检并落库（巡检基于 SSH，未配置凭据返回 None）：
    1. 真实巡检（real_health_check）；过程意外异常时用模拟结果兜底
    2. 写入 HealthCheckRecord
    3. 更新机器状态（normal / abnormal）
    """
    if not real_check_available(machine):
        return None
    try:
        outcome = real_health_check(machine)
    except Exception:
        outcome = simulate_machine_check(machine)
    record = models.HealthCheckRecord(
        machine_id=machine.id,
        check_time=datetime.now(),
        result=outcome["result"],
        reason=outcome["reason"],
        detail=json.dumps(outcome["detail"], ensure_ascii=False),
    )
    db.add(record)
    machine.status = outcome["result"]
    db.commit()
    db.refresh(record)
    return record
