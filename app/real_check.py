"""
真实巡检 / 信息采集模块（SSH 方式）

巡检基于 SSH 登录执行（机器需先配置 SSH 用户名 + 密码），检查项固定为：
1. SSH 连通性        TCP 端口 + SSH 登录验证
2. 内存使用率        /proc/meminfo（超过阈值判异常）
3. 磁盘使用率        df -P（/ 与 /data，超过阈值判异常）
4. NPU/GPU 状态      Ascend: npu-smi info；CUDA: nvidia-smi；通用: 无加速卡检查
5. NPU/GPU 驱动版本  Ascend: npu-smi info -v / driver/version.info；CUDA: nvidia-smi 查询
6. 网卡驱动版本      ethtool -i（物理网卡），含网卡 up/down 状态
7. Docker 配置       是否安装 + 服务是否运行 + 开机自启 + 版本

未配置 SSH 凭据的机器不支持巡检（路由/任务层负责拦截并提示）；
巡检过程出现意外异常时由 health_sim 的模拟逻辑兜底，流程不中断。

paramiko 为纯 Python 实现，Windows / Linux 均可运行，无需平台侧安装 ssh 客户端。
"""
import re
import socket

from app import models

# 阈值设定
MEM_THRESHOLD = 90      # 内存使用率 %
DISK_THRESHOLD = 90     # 磁盘使用率 %

# 提醒级检查项：异常时标「警告」（黄色），不影响机器正常/异常结论；
# 其余项（SSH 连通性 / NPU/GPU 状态 / NPU/GPU 驱动版本）异常仍判「异常」（红色）
WARN_ITEMS = {"内存使用率", "磁盘使用率", "网卡驱动版本", "Docker 配置"}


def _detail_item(item: str, ok: bool, msg: str) -> dict:
    """组装检查项结果：提醒级项异常标「警告」，其余标「异常」"""
    if ok:
        status = "normal"
    elif item in WARN_ITEMS:
        status = "warning"
    else:
        status = "abnormal"
    return {"item": item, "status": status, "msg": msg}

CONNECT_TIMEOUT = 4      # TCP / SSH 连接超时（秒）；不可达机器快速失败，避免页面久等
CMD_TIMEOUT = 10         # 单条远程命令超时（秒）

try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def tcp_connect(ip: str, port: int, timeout: int = CONNECT_TIMEOUT):
    """TCP 端口连通性检测，返回 (ok, msg)"""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True, f"{ip}:{port} 端口可达"
    except OSError as exc:
        return False, f"{ip}:{port} 连接失败：{exc}"


def _try_connect(machine: models.Machine):
    """SSH 登录，成功返回 (client, None)，失败返回 (None, 原因)"""
    if not HAS_PARAMIKO:
        return None, "paramiko 未安装（pip install paramiko）"
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            machine.ip, port=machine.ssh_port or 22,
            username=machine.ssh_username, password=machine.ssh_password,
            timeout=CONNECT_TIMEOUT, banner_timeout=CONNECT_TIMEOUT,
            auth_timeout=CONNECT_TIMEOUT, allow_agent=False, look_for_keys=False,
        )
        return client, None
    except Exception as exc:
        try:
            client.close()
        except Exception:
            pass
        return None, str(exc)


def _ssh_run(client, cmd: str, timeout: int = CMD_TIMEOUT):
    """执行远程命令，返回 (exit_code, stdout, stderr)；异常时返回 (-1, '', err)"""
    try:
        _stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err
    except Exception as exc:
        return -1, "", str(exc)


def real_check_available(machine: models.Machine) -> bool:
    """机器是否具备真实巡检条件（SSH 凭据已配置 + paramiko 可用）"""
    return bool(machine.ssh_username and machine.ssh_password and HAS_PARAMIKO)


def check_mode(machine: models.Machine) -> str:
    """巡检模式说明（用于页面与日志展示）"""
    if real_check_available(machine):
        return "真实 SSH 巡检"
    return "未配置 SSH 凭据，无法巡检"


def test_ssh_connection(machine: models.Machine):
    """快速连通性测试（机器列表 / 详情页按钮），返回 (ok, msg)"""
    port = machine.ssh_port or 22
    ok, msg = tcp_connect(machine.ip, port)
    if not ok:
        return False, msg
    if machine.ssh_username and machine.ssh_password:
        client, err = _try_connect(machine)
        if client is None:
            return False, f"端口可达，但 SSH 登录失败：{err}"
        try:
            return True, f"SSH 登录成功：{machine.ssh_username}@{machine.ip}:{port}"
        finally:
            client.close()
    return True, f"{msg}（未配置 SSH 凭据，巡检/采集将使用模拟模式）"


# ---------------------------------------------------------------------------
# 具体检查项
# ---------------------------------------------------------------------------
def _mem_usage(client):
    """内存使用率（%），返回 (pct, total_kb)，失败返回 (None, None)"""
    rc, out, _ = _ssh_run(client, "grep -E 'MemTotal|MemAvailable' /proc/meminfo")
    if rc != 0:
        return None, None
    values = {}
    for line in out.splitlines():
        parts = line.split(":")
        nums = re.findall(r"\d+", parts[1]) if len(parts) == 2 else []
        if nums:
            values[parts[0].strip()] = int(nums[0])
    total, avail = values.get("MemTotal"), values.get("MemAvailable")
    if not total or avail is None or total <= 0:
        return None, None
    return round((total - avail) / total * 100), total


def _disk_usage(client):
    """磁盘使用率，返回 [(挂载点, 使用%, 总G, 已用G)]"""
    rc, out, _ = _ssh_run(client, "df -P / 2>/dev/null; df -P /data 2>/dev/null")
    rows = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6:
            try:
                pct = int(parts[4].rstrip("%"))
                total_g = round(int(parts[1]) * 512 / 1024 / 1024 / 1024)
                used_g = round(int(parts[2]) * 512 / 1024 / 1024 / 1024)
                rows.append((parts[5], pct, total_g, used_g))
            except ValueError:
                continue
    return rows


def _accel_status(client, env_type: str):
    """NPU/GPU 状态检查，返回 (ok, msg, names)"""
    if env_type == "CUDA":
        rc, out, _ = _ssh_run(
            client, "nvidia-smi --query-gpu=name,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null")
        gpus = [line.strip() for line in out.splitlines() if line.strip()]
        if rc == 0 and gpus:
            names = [g.split(",")[0].strip() for g in gpus]
            return True, "GPU 正常：" + " / ".join(names), names
        return False, "nvidia-smi 不可用或未检测到 GPU", []
    if env_type == "Ascend":
        rc, out, _ = _ssh_run(client, "npu-smi info 2>/dev/null")
        if rc == 0 and out.strip():
            m = re.search(r"(Atlas[\w\- ]*|Ascend\s*\w+)", out)
            return True, "NPU 正常：" + (m.group(1).strip() if m else "npu-smi 响应正常"), \
                   [m.group(1).strip()] if m else []
        return False, "npu-smi 不可用或未检测到 NPU", []
    return True, "通用环境，无加速卡检查", []


def _accel_driver(client, env_type: str):
    """NPU/GPU 驱动版本（返回具体版本号），返回 (ok, msg)"""
    if env_type == "CUDA":
        rc, out, _ = _ssh_run(
            client, "nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1")
        version = out.strip()
        if rc == 0 and version:
            return True, f"NVIDIA 驱动版本：{version}"
        return False, "无法获取 GPU 驱动版本（nvidia-smi 不可用）"
    if env_type == "Ascend":
        # npu-smi info -v：不同版本输出格式不同，只认含 driver 的行，避免误报 npu-smi 自身版本
        rc, out, _ = _ssh_run(client, "npu-smi info -v 2>/dev/null")
        if rc == 0 and out.strip():
            for line in out.splitlines():
                if re.search(r"driver", line, re.I) and (":" in line or "=" in line):
                    return True, "NPU 驱动版本：" + line.strip()
        # 退路：Ascend 驱动 / 固件版本文件
        rc, out, _ = _ssh_run(
            client,
            "cat /usr/local/Ascend/driver/version.info 2>/dev/null; echo '/'; "
            "cat /usr/local/Ascend/firmware/version.info 2>/dev/null")
        parts = [p.strip() for p in out.split("/")]
        drv = parts[0] if len(parts) > 0 and parts[0] else ""
        fw = parts[1] if len(parts) > 1 and parts[1] else ""
        if drv:
            msg = f"NPU 驱动版本：{drv}"
            if fw:
                msg += f"，固件版本：{fw}"
            return True, msg
        return False, "无法获取 NPU 驱动版本（npu-smi info -v 与 driver/version.info 均不可读）"
    return True, "通用环境，无加速卡驱动检查"


def _nic_drivers(client):
    """物理网卡驱动版本（ethtool -i），返回 (ok, msg, nics)
    nics 元素形如 {"iface": "eth0", "driver": "hinic9", "version": "2.3.5.1", "state": "up"}
    """
    cmd = (
        'for i in $(ls /sys/class/net 2>/dev/null); do\n'
        '  [ "$i" = "lo" ] && continue\n'
        '  [ -e "/sys/class/net/$i/device" ] || continue\n'
        '  state=$(cat /sys/class/net/$i/operstate 2>/dev/null)\n'
        '  echo "IFACE=$i STATE=$state"\n'
        '  ethtool -i "$i" 2>/dev/null | grep -E "^(driver|version):" || echo "NO-ETHTOOL"\n'
        'done'
    )
    rc, out, _ = _ssh_run(client, cmd)
    nics, current = [], None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("IFACE="):
            m = re.match(r"IFACE=(\S+)\s+STATE=(\S*)", line)
            current = {"iface": m.group(1), "driver": "", "version": "", "state": m.group(2) or "unknown"} if m else None
            if current:
                nics.append(current)
        elif current is not None:
            if line == "NO-ETHTOOL":
                current["driver"] = "ethtool缺失"
            elif line.startswith("driver:"):
                current["driver"] = line.split(":", 1)[1].strip()
            elif line.startswith("version:"):
                current["version"] = line.split(":", 1)[1].strip()

    if not nics:
        return False, "未发现物理网卡（仅回环/虚拟接口）", nics
    readable = [n for n in nics if n["driver"] and n["driver"] != "ethtool缺失" and n["version"]]
    if not readable:
        return False, "ethtool 不可用，无法读取网卡驱动版本（可在目标机安装 ethtool）", nics
    msg = "；".join(
        f"{n['iface']}（{n['driver']} {n['version']}，{n['state']}）"
        for n in nics)
    return True, "网卡驱动：" + msg, nics


def _docker_status(client):
    """Docker 配置检查：是否安装 / 服务运行 / 开机自启 / 版本，返回 (ok, msg)"""
    cmd = ('v=$(docker --version 2>/dev/null); '
           'a=$(systemctl is-active docker 2>/dev/null); '
           'e=$(systemctl is-enabled docker 2>/dev/null); '
           'echo "VER=[$v] ACTIVE=[$a] ENABLED=[$e]"')
    rc, out, _ = _ssh_run(client, cmd)
    m = re.search(r"VER=\[(.*?)\]\s+ACTIVE=\[(.*?)\]\s+ENABLED=\[(.*?)\]", out)
    if not m:
        return False, "Docker 状态采集失败"
    ver, active, enabled = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    if not ver:
        return False, "未安装 Docker（目标机无 docker 命令）"
    if active == "active":
        extra = ""
        if enabled == "enabled":
            extra = "，已设置开机自启"
        elif enabled == "disabled":
            extra = "，未设置开机自启"
        return True, f"Docker 正常：{ver}{extra}"
    if active in ("inactive", "failed"):
        return False, f"Docker 已安装（{ver}）但服务未运行（状态：{active}）"
    # systemctl 不可用时降级用 docker info 判断守护进程
    rc2, _o, _e = _ssh_run(client, "docker info >/dev/null 2>&1 && echo OK")
    if rc2 == 0:
        return True, f"Docker 正常：{ver}"
    return False, f"Docker 已安装（{ver}）但守护进程无响应"


# ---------------------------------------------------------------------------
# 对外入口：真实健康检查 / 真实信息采集
# ---------------------------------------------------------------------------
def real_health_check(machine: models.Machine) -> dict:
    """
    真实健康检查（要求机器已配置 SSH 凭据），返回结构：
        {"result": "normal"/"abnormal", "reason": "...", "detail": [...]}
    """
    detail, reasons, warnings = [], [], []
    port = machine.ssh_port or 22

    # 1. SSH 连通性（TCP + 登录）
    tcp_ok, tcp_msg = tcp_connect(machine.ip, port)
    client = None
    auth_msg = ""
    if tcp_ok and machine.ssh_username and machine.ssh_password:
        client, auth_err = _try_connect(machine)
        auth_msg = "" if client else f"，登录失败：{auth_err}"
        if client is None:
            reasons.append(f"SSH 登录失败（{auth_err}）")
    elif tcp_ok:
        auth_msg = "，未配置登录凭据"
    detail.append({
        "item": "SSH 连通性",
        "status": "normal" if (tcp_ok and client is not None) else "abnormal",
        "msg": tcp_msg + auth_msg,
    })
    if not tcp_ok:
        reasons.append(f"SSH 端口 {port} 无法连接")

    try:
        if client is not None:
            # ---- 已登录：执行全部真实检查（各项给出具体查到的版本/数值）----
            mem, total_kb = _mem_usage(client)
            if mem is None:
                detail.append(_detail_item("内存使用率", False, "采集失败（/proc/meminfo）"))
                warnings.append("内存使用率采集失败")
            else:
                ok = mem < MEM_THRESHOLD
                total_g = round((total_kb or 0) / 1024 / 1024)
                avail_g = round(total_g * (100 - mem) / 100)
                detail.append(_detail_item(
                    "内存使用率", ok,
                    f"使用率 {mem}%（总 {total_g}G，可用 {avail_g}G，阈值 {MEM_THRESHOLD}%）"))
                if not ok:
                    warnings.append(f"内存使用率过高（{mem}%）")

            disks = _disk_usage(client)
            if not disks:
                detail.append(_detail_item("磁盘使用率", False, "采集失败（df）"))
                warnings.append("磁盘使用率采集失败")
            else:
                worst_mount, worst, _tg, _ug = max(disks, key=lambda x: x[1])
                ok = worst < DISK_THRESHOLD
                detail.append(_detail_item(
                    "磁盘使用率", ok,
                    "，".join(f"{mount} 使用 {ug}G/{tg}G（{pct}%）"
                              for mount, pct, tg, ug in disks)
                    + f"（阈值 {DISK_THRESHOLD}%）"))
                if not ok:
                    warnings.append(f"磁盘使用率过高（{worst_mount} {worst}%）")

            accel_ok, accel_msg, _names = _accel_status(client, machine.env_type)
            detail.append(_detail_item("NPU/GPU 状态", accel_ok, accel_msg))
            if not accel_ok:
                reasons.append("NPU/GPU 状态异常")

            drv_ok, drv_msg = _accel_driver(client, machine.env_type)
            detail.append(_detail_item("NPU/GPU 驱动版本", drv_ok, drv_msg))
            if not drv_ok:
                reasons.append("NPU/GPU 驱动版本获取失败")

            nic_ok, nic_msg, _nics = _nic_drivers(client)
            detail.append(_detail_item("网卡驱动版本", nic_ok, nic_msg))
            if not nic_ok:
                warnings.append("网卡驱动版本获取失败")

            docker_ok, docker_msg = _docker_status(client)
            detail.append(_detail_item("Docker 配置", docker_ok, docker_msg))
            if not docker_ok:
                warnings.append("Docker 未配置或未运行")
        # SSH 不通时其余检查项未执行，不再逐项标红，由巡检总结统一说明
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    # ---- 总结：汇总各项正常/警告/异常情况 ----
    checked = [d for d in detail if d["item"] != "巡检总结"]
    abnormal_items = [d["item"] for d in checked if d["status"] == "abnormal"]
    warning_items = [d["item"] for d in checked if d["status"] == "warning"]
    if client is not None:
        normal_count = len(checked) - len(abnormal_items) - len(warning_items)
        parts = [f"共 {len(checked)} 项检查：{normal_count} 项正常"]
        if warning_items:
            parts.append(f"{len(warning_items)} 项警告（{'、'.join(warning_items)}）")
        if abnormal_items:
            parts.append(f"{len(abnormal_items)} 项异常（{'、'.join(abnormal_items)}）")
        if not warning_items and not abnormal_items:
            parts.append("未发现异常")
        summary_msg = "，".join(parts)
        summary_status = "abnormal" if abnormal_items else ("warning" if warning_items else "normal")
    else:
        summary_msg = "SSH 无法连通/登录，其余检查项均无法执行，请检查网络与 SSH 凭据后重试"
        summary_status = "abnormal"
    detail.append({"item": "巡检总结", "status": summary_status, "msg": summary_msg})

    return {
        "result": "abnormal" if abnormal_items else ("warning" if warning_items else "normal"),
        "reason": "；".join(reasons) if reasons else "；".join(warnings),
        "detail": detail,
    }


def real_collect(machine: models.Machine):
    """
    真实机器信息采集（机器信息采集任务）。
    返回 (ok, updates, logs)：
        ok       采集是否成功（SSH 登录 + 核心命令执行成功）
        updates  可回写台账的字段 {os_info, cpu, memory, arch, hardware_info}
        logs     任务日志行
    """
    logs = []
    client, err = _try_connect(machine)
    if client is None:
        return False, {}, [f"SSH 登录失败：{err}"]
    updates = {}
    try:
        logs.append(f"连接 {machine.ip}:{machine.ssh_port or 22} ... SSH 登录成功（{machine.ssh_username}）")

        # 操作系统
        rc, out, _ = _ssh_run(client, "cat /etc/os-release 2>/dev/null | grep PRETTY_NAME | cut -d'\"' -f2; uname -sr")
        os_line = out.strip().splitlines()[0].strip() if out.strip() else ""
        if os_line:
            updates["os_info"] = os_line
        logs.append(f"操作系统：{os_line or '未知'}")

        # 架构
        rc, out, _ = _ssh_run(client, "uname -m")
        kernel_arch = out.strip()
        arch_map = {"x86_64": "x86_64", "aarch64": "ARM64"}
        if kernel_arch in arch_map:
            updates["arch"] = arch_map[kernel_arch]
        logs.append(f"架构：{kernel_arch} -> {arch_map.get(kernel_arch, kernel_arch)}")

        # CPU
        rc, out, _ = _ssh_run(client, "lscpu 2>/dev/null | grep -E '^CPU\\(s\\):|Model name' | head -2")
        cores, model = 0, ""
        for line in out.splitlines():
            if line.startswith("CPU(s):"):
                nums = re.findall(r"\d+", line)
                cores = int(nums[0]) if nums else 0
            elif "Model name" in line:
                model = line.split(":", 1)[1].strip()
        if cores:
            updates["cpu"] = f"{cores}C"
        logs.append(f"CPU：{model or '未知型号'} {cores} 核")

        # 内存
        mem, total_kb = _mem_usage(client)
        if total_kb:
            gb = round(total_kb / 1024 / 1024)
            updates["memory"] = f"{gb}G"
            logs.append(f"内存：共 {gb}G，使用率 {mem}%")
        else:
            logs.append("内存：采集失败")

        # 磁盘
        disks = _disk_usage(client)
        if disks:
            logs.append("磁盘：" + "，".join(f"{mount} 使用 {ug}G/{tg}G（{pct}%）"
                                            for mount, pct, tg, ug in disks))

        # 加速卡与驱动
        accel_ok, accel_msg, names = _accel_status(client, machine.env_type)
        if names:
            updates["hardware_info"] = " x".join(names[:4]) if len(names) > 1 else names[0]
        logs.append(f"加速卡：{accel_msg}")
        drv_ok, drv_msg = _accel_driver(client, machine.env_type)
        logs.append(f"驱动：{drv_msg}")

        # 网卡 / Docker（补充信息）
        nic_ok, nic_msg, _nics = _nic_drivers(client)
        logs.append(nic_msg)
        docker_ok, docker_msg = _docker_status(client)
        logs.append(docker_msg)

        logs.append("信息采集完成（真实 SSH 采集）")
        return True, updates, logs
    finally:
        try:
            client.close()
        except Exception:
            pass
