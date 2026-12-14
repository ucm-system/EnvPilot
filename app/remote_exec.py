"""
SSH 远程脚本执行模块（EnvPilot ↔ envpilot.sh 单文件运维脚本对接层）

工作方式
--------
1. 通过 paramiko SSH 登录目标机（复用机器台账中登记的凭据）
2. 用 SFTP 把单文件脚本 scripts/envpilot.sh 推送到目标机 /tmp
3. 以 `bash envpilot.sh <command> [选项]` 方式执行
4. 实时逐行读取 stdout/stderr，通过回调写入任务日志
5. 执行结束后清理远程临时文件

脚本约定
--------
- 脚本：scripts/envpilot.sh（单文件，约 66KB，含全部 7 个模块）
- 调用：envpilot.sh <command> [--arch x86|arm] [其他选项]
- 命令：network / mirror / docker / k8s / driver-mlnx / driver-ascend /
        driver-1823 / driver-nvidia / flow-control / bandwidth
- 退出码：0 成功，非 0 失败；stdout 即任务日志

说明：架构参数取值为 x86 / arm（非 x86_64 / ARM64），由 _arch_arg() 转换。
"""
import os
import shlex
import uuid
from typing import Callable, Dict, List, Optional, Tuple

try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

# 项目根目录
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 运维脚本目录与单文件脚本名
SCRIPTS_DIR = "scripts"
SINGLE_SCRIPT = "envpilot.sh"
SINGLE_SCRIPT_PATH = os.path.join(PROJECT_ROOT, SCRIPTS_DIR, SINGLE_SCRIPT)

CONNECT_TIMEOUT = 16          # 连接超时（秒）
SCRIPT_TIMEOUT = 3600         # 脚本整体执行超时（秒）；驱动/镜像安装可能较久
REMOTE_RUNROOT = "/tmp"       # 远程临时目录根

LogFn = Callable[[str], None]


class RemoteExecError(Exception):
    """远程执行异常"""


def _ssh_client(machine, timeout: int = CONNECT_TIMEOUT):
    """建立 SSH 连接，返回 paramiko.SSHClient；失败抛 RemoteExecError"""
    if not HAS_PARAMIKO:
        raise RemoteExecError("paramiko 未安装（pip install paramiko）")
    if not (machine.ssh_username and machine.ssh_password):
        raise RemoteExecError(
            f"{machine.hostname} 未配置 SSH 用户名/密码，无法远程执行脚本")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            machine.ip, port=machine.ssh_port or 22,
            username=machine.ssh_username, password=machine.ssh_password,
            timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
            allow_agent=False, look_for_keys=False,
        )
        return client
    except Exception as exc:
        try:
            client.close()
        except Exception:
            pass
        raise RemoteExecError(f"SSH 登录失败（{machine.ip}:{machine.ssh_port or 22}）：{exc}")


def _arch_arg(arch: str) -> str:
    """
    把平台架构值转换成脚本认识的 --arch 取值。
    平台：x86_64 / ARM64 （以及 aarch64 / amd64 别名）
    脚本：x86 / arm
    """
    a = (arch or "").strip().lower()
    if a in ("x86_64", "amd64", "x64", "x86"):
        return "x86"
    if a in ("arm64", "aarch64", "arm"):
        return "arm"
    return "auto"   # 交给脚本按 uname -m 自行判断


def script_available() -> bool:
    """单文件脚本是否存在"""
    return os.path.isfile(SINGLE_SCRIPT_PATH)


def check_scripts() -> Dict[str, bool]:
    """供页面自检：单文件脚本是否就绪"""
    return {SINGLE_SCRIPT: script_available()}


def _iter_channel_lines(channel, timeout: float = SCRIPT_TIMEOUT):
    """逐行读取通道输出（stdout + stderr 合并）。超时或通道关闭时结束。"""
    import time

    channel.settimeout(1.0)
    buf = ""
    deadline = time.time() + timeout
    while True:
        if time.time() > deadline:
            yield "[EnvPilot] 脚本执行超时（超过 %d 秒），已终止读取" % timeout
            return
        try:
            chunk = channel.recv(4096)
        except Exception:
            if channel.exit_status_ready():
                break
            continue
        if not chunk:
            if channel.exit_status_ready():
                break
            continue
        buf += chunk.decode("utf-8", "replace")
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            yield line.rstrip("\r")
    if buf.strip():
        yield buf.rstrip("\r")


def run_script_on_machine(
    machine,
    command: str,
    arch: str = "",
    extra_args: Optional[List[str]] = None,
    timeout: int = SCRIPT_TIMEOUT,
    on_log: Optional[LogFn] = None,
    sudo: bool = False,
    keep_remote: bool = False,
) -> Tuple[int, str]:
    """
    在目标机上远程执行 envpilot.sh 的指定子命令。

    参数:
        machine     目标机器（需含 ip / ssh_port / ssh_username / ssh_password）
        command     脚本子命令：network / mirror / docker / k8s /
                    driver-mlnx / driver-ascend / driver-1823 / driver-nvidia /
                    flow-control / bandwidth
        arch        平台架构值（x86_64 / ARM64），自动转成脚本的 x86 / arm
        extra_args  额外命令行参数，如 ["--mode", "online"]、["--kind", "1823"]
        on_log      日志回调（逐行）
        sudo        是否以 sudo 执行（目标机 SSH 用户非 root 时需要）

    返回 (exit_code, 摘要)；exit_code 0 表示成功。
    """
    log = on_log or (lambda _l: None)
    extra = extra_args or []

    if not script_available():
        raise RemoteExecError(f"本地未找到脚本文件：{SINGLE_SCRIPT_PATH}")

    client = _ssh_client(machine)
    remote_path = f"{REMOTE_RUNROOT}/envpilot-{uuid.uuid4().hex[:12]}.sh"
    exit_code = -1
    try:
        # 1. 上传单文件脚本
        sftp = client.open_sftp()
        try:
            size = os.path.getsize(SINGLE_SCRIPT_PATH)
            log(f"[EnvPilot] 上传脚本 {SINGLE_SCRIPT}（{size / 1024:.1f} KB）"
                f" → {machine.hostname}:{remote_path}")
            sftp.put(SINGLE_SCRIPT_PATH, remote_path)
            log("[EnvPilot] 上传完成")
        finally:
            sftp.close()

        # 2. 组装命令
        cmd_parts = [f"bash {shlex.quote(remote_path)} {shlex.quote(command)}"]
        arch_value = _arch_arg(arch)
        if arch_value:
            cmd_parts.extend(["--arch", arch_value])
        cmd_parts.extend(shlex.quote(a) for a in extra)
        inner = " ".join(cmd_parts)

        if sudo:
            log("[EnvPilot] 登录用户非 root，通过 sudo 执行（需目标机已配置 NOPASSWD）")
            remote_cmd = f"sudo -n bash -c {shlex.quote(inner)}"
        else:
            remote_cmd = inner

        log(f"[EnvPilot] 执行：{inner}")
        log("[EnvPilot] ---------------- 脚本输出开始 ----------------")

        # 3. 执行并实时读取输出
        _stdin, stdout, _stderr = client.exec_command(remote_cmd, timeout=timeout, get_pty=True)
        channel = stdout.channel
        channel.set_combine_stderr(True)

        for line in _iter_channel_lines(channel, timeout=timeout):
            log(line)

        exit_code = channel.recv_exit_status()
        log("[EnvPilot] ---------------- 脚本输出结束 ----------------")
        log(f"[EnvPilot] 脚本退出码：{exit_code}")
        return exit_code, f"退出码 {exit_code}"

    finally:
        # 4. 清理远程脚本
        try:
            if not keep_remote:
                _i, o, _e = client.exec_command(f"rm -f {shlex.quote(remote_path)}", timeout=30)
                o.channel.recv_exit_status()
            else:
                log(f"[EnvPilot] 已保留远程脚本：{remote_path}")
        except Exception:
            pass
        try:
            client.close()
        except Exception:
            pass


def run_builtin_diagnose(machine, on_log: Optional[LogFn] = None,
                         timeout: int = SCRIPT_TIMEOUT) -> Tuple[int, str]:
    """
    内置「通用故障排查与修复」实现（repair_check）：
    只读检查 + 对停摆的基础服务做 restart 恢复。
    不依赖外部脚本，使用一组只读命令采集诊断信息。
    """
    log = on_log or (lambda _l: None)
    client = _ssh_client(machine)
    problems: List[str] = []
    # 非 root 登录时，服务重启等修复动作走 sudo（目标机需已配置 NOPASSWD）
    sudo_prefix = "" if (machine.ssh_username or "").strip() == "root" else "sudo -n "

    def run(cmd: str) -> Tuple[int, str]:
        try:
            _i, o, _e = client.exec_command(cmd, timeout=60)
            out = o.read().decode("utf-8", "replace")
            rc = o.channel.recv_exit_status()
            return rc, out.strip()
        except Exception as exc:
            return -1, str(exc)

    try:
        log("[EnvPilot] 开始通用故障排查（只读为主）")
        log(f"[EnvPilot] 目标：{machine.hostname}（{machine.ip}），"
            f"架构 {machine.arch}，环境 {machine.env_type}")

        # 1. 基础连通与系统信息
        rc, out = run("uname -a")
        log(f"[1/8] 系统信息：{out if rc == 0 else '读取失败'}")

        # 2. 磁盘空间
        rc, out = run("df -P / | tail -1")
        if rc == 0 and out:
            cols = out.split()
            use = cols[4] if len(cols) >= 5 else "?"
            log(f"[2/8] 根分区使用率：{use}")
            try:
                if int(use.rstrip("%")) > 90:
                    problems.append(f"根分区使用率过高（{use}）")
            except ValueError:
                pass
        else:
            log("[2/8] 磁盘信息读取失败")

        # 3. 内存
        rc, out = run("free -m | awk '/^Mem:/{print $3\" \"$2}'")
        if rc == 0 and out:
            parts = out.split()
            if len(parts) == 2 and int(parts[1]) > 0:
                pct = int(int(parts[0]) * 100 / int(parts[1]))
                log(f"[3/8] 内存使用率：{pct}%（{parts[0]}M / {parts[1]}M）")
                if pct > 90:
                    problems.append(f"内存使用率过高（{pct}%）")
        else:
            log("[3/8] 内存信息读取失败")

        # 4. Docker 服务
        rc, _ = run("command -v docker")
        if rc == 0:
            rc2, st = run("systemctl is-active docker")
            log(f"[4/8] Docker 服务状态：{st or '未知'}")
            if st != "active":
                problems.append("Docker 服务未运行")
                log("[4/8] 尝试启动 Docker 服务...")
                run(sudo_prefix + "systemctl restart docker")
                rc3, st3 = run("systemctl is-active docker")
                log(f"[4/8] 重启后状态：{st3 or '未知'}")
                if st3 == "active":
                    problems.remove("Docker 服务未运行")
                    log("[4/8] Docker 服务已恢复")
        else:
            log("[4/8] 未安装 Docker")

        # 5. containerd 服务
        rc, _ = run("command -v containerd")
        if rc == 0:
            rc2, st = run("systemctl is-active containerd")
            log(f"[5/8] containerd 服务状态：{st or '未知'}")
            if st != "active":
                problems.append("containerd 服务未运行")
                run(sudo_prefix + "systemctl restart containerd")
                rc3, st3 = run("systemctl is-active containerd")
                log(f"[5/8] 重启后状态：{st3 or '未知'}")
                if st3 == "active":
                    problems.remove("containerd 服务未运行")
        else:
            log("[5/8] 未安装 containerd")

        # 6. 加速卡状态
        if machine.env_type == "Ascend":
            rc, out = run("npu-smi info 2>&1 | head -5")
            log(f"[6/8] NPU 状态：{'正常' if rc == 0 else '异常'}")
            if rc != 0:
                problems.append("npu-smi 执行异常")
        elif machine.env_type == "CUDA":
            rc, out = run("nvidia-smi --query-gpu=name --format=csv,noheader 2>&1 | head -5")
            log(f"[6/8] GPU 状态：{'正常' if rc == 0 else '异常'}（{out.splitlines()[0] if out else '-'}）")
            if rc != 0:
                problems.append("nvidia-smi 执行异常")
        else:
            log("[6/8] 通用环境，跳过加速卡检查")

        # 7. 关键驱动（网卡）
        rc, out = run("ethtool -i $(ip -o link show | awk -F': ' '$2!=\"lo\"{print $2; exit}') 2>/dev/null | head -3")
        log(f"[7/8] 网卡驱动：{out.replace(chr(10), ' ')[:120] if out else '读取失败（可能缺少 ethtool）'}")

        # 8. 时间同步
        rc, out = run("timedatectl 2>/dev/null | grep -E 'synchronized|Time zone' | head -2")
        log(f"[8/8] 时间同步：{out.replace(chr(10), '；') if out else '无法读取'}")

        # 结论
        log("[EnvPilot] ---------------- 诊断结论 ----------------")
        if problems:
            for p in problems:
                log(f"[EnvPilot] ✗ {p}")
            return 1, "；".join(problems)
        log("[EnvPilot] ✓ 未发现明显异常，基础服务运行正常")
        return 0, "未发现明显异常"

    finally:
        try:
            client.close()
        except Exception:
            pass
