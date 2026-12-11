"""
任务子类型注册表（EnvPreCheck 能力接入）

设计说明
--------
EnvPilot 一期的任务类型固定为 5 类（collect / health / setup / init / repair）。
本模块在不改变这 5 类主类型的前提下，为「环境搭建 / 环境初始化 / 故障修复」三类
真实运维任务增加「执行子类型」（kind），把 EnvPreCheck 的能力接入进来：

    环境初始化 (init)
        ├── network        网络配置（业务 IP + 路由）
        ├── mirror         镜像源配置（internal / huaweicloud）
        ├── docker         Docker 安装
        └── k8s            K8S 节点初始化

    环境搭建 (setup)
        ├── driver_mlnx    Mellanox OFED 驱动
        ├── driver_ascend  Ascend HDK 驱动 + 固件
        ├── driver_1823    1823 网卡驱动 + 固件
        ├── driver_nvidia  NVIDIA 驱动 + CUDA + Container Toolkit
        └── flow_control   流控 / QoS 配置（Mellanox / 1823）

    故障修复 (repair)
        └── repair_check   通用故障排查与基础服务修复

脚本组织
--------
全部运维逻辑收敛在**单个脚本** `scripts/envpilot.sh` 中，通过子命令区分能力：

    bash envpilot.sh <command> [--arch x86|arm] [其他选项]

本模块的 `command` 字段即对应脚本子命令。

注意：安装操作系统属于人工操作，不纳入任务管理。
"""
from typing import Dict, List, Optional

# 单文件脚本路径（相对项目根，与 run.py 同级）
SCRIPT_FILE = "scripts/envpilot.sh"

# ---------------------------------------------------------------------------
# 主类型 -> 子类型清单
# ---------------------------------------------------------------------------

INIT_KINDS = ["network", "mirror", "docker", "k8s"]
SETUP_KINDS = ["driver_mlnx", "driver_ascend", "driver_1823", "driver_nvidia", "flow_control"]
REPAIR_KINDS = ["repair_check"]

#: 主类型 -> 其子类型列表
KINDS_BY_TASK_TYPE: Dict[str, List[str]] = {
    "init": INIT_KINDS,
    "setup": SETUP_KINDS,
    "repair": REPAIR_KINDS,
}


# ---------------------------------------------------------------------------
# 子类型定义
# ---------------------------------------------------------------------------
TASK_KINDS: Dict[str, dict] = {
    # ======================= 环境初始化 =======================
    "network": {
        "key": "network",
        "task_type": "init",
        "command": "network",
        "label": "网络配置",
        "short": "业务 IP / 路由",
        "description": "配置业务网卡 IP 与默认路由（x86 走 netplan，ARM 走 sysconfig），支持按管理 IP 自动匹配预置规划。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 1,
        "note": "会重启网卡，配置错误可能导致 SSH 断开；建议保持 BMC 控制台会话以便救援。",
    },
    "mirror": {
        "key": "mirror",
        "task_type": "init",
        "command": "mirror",
        "label": "镜像源配置",
        "short": "apt / yum 源",
        "description": "切换系统软件源为内网（internal）或华为云（huaweicloud），并刷新缓存。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 2,
        "note": "外网受限环境请选择 internal。",
        "params": [
            {"name": "agent", "label": "镜像源", "type": "select",
             "options": [("internal", "内网（mirrors.tools.huawei.com）"),
                         ("huaweicloud", "华为云（mirrors.huaweicloud.com）")],
             "default": "internal"},
        ],
    },
    "docker": {
        "key": "docker",
        "task_type": "init",
        "command": "docker",
        "label": "Docker 安装",
        "short": "离线二进制安装",
        "description": "离线安装 Docker，配置 systemd 服务（数据目录 /data/docker）并设置开机自启。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 3,
        "note": "已安装 Docker 时自动跳过（幂等）。",
    },
    "k8s": {
        "key": "k8s",
        "task_type": "init",
        "command": "k8s",
        "label": "K8S 节点初始化",
        "short": "containerd + kubelet",
        "description": "关闭防火墙/swap/SELinux、内核与 sysctl 调优、时间同步、安装 runc/containerd/kube 组件并配置加速器 runtime。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 4,
        "note": "需先完成 Docker 安装与网络配置；执行后按日志提示在主节点生成 join 命令。",
        "params": [
            {"name": "hostname", "label": "节点主机名", "type": "text",
             "placeholder": "留空则使用目标机当前主机名", "default": ""},
        ],
    },

    # ======================= 环境搭建 =======================
    "driver_mlnx": {
        "key": "driver_mlnx",
        "task_type": "setup",
        "command": "driver-mlnx",
        "label": "Mellanox OFED 驱动安装",
        "short": "MLNX OFED",
        "description": "安装 Mellanox OFED 网卡驱动（含 NFS-RDMA 支持），并重启 openibd 服务。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 5,
        "note": "安装完成后建议重启服务器以生效。",
    },
    "driver_ascend": {
        "key": "driver_ascend",
        "task_type": "setup",
        "command": "driver-ascend",
        "label": "Ascend HDK 驱动安装",
        "short": "NPU 驱动 + 固件",
        "description": "安装昇腾 NPU 驱动与固件，创建 HwHiAiUser 用户，并以 npu-smi 验证。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": ["Ascend"],
        "order": 5,
        "note": "仅适用于环境类型为「Ascend」的机器。",
    },
    "driver_1823": {
        "key": "driver_1823",
        "task_type": "setup",
        "command": "driver-1823",
        "label": "1823 网卡驱动安装",
        "short": "1823 驱动 + 固件",
        "description": "安装 1823 网卡 RDMA 驱动并升级固件，以 hinicadm3 校验版本。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 5,
        "note": "安装完成后建议重启服务器使固件生效。",
    },
    "driver_nvidia": {
        "key": "driver_nvidia",
        "task_type": "setup",
        "command": "driver-nvidia",
        "label": "NVIDIA 驱动环境安装",
        "short": "驱动 + CUDA + Toolkit",
        "description": "禁用 nouveau，安装 NVIDIA 驱动、CUDA Toolkit、Fabric Manager、持久化服务与 Container Toolkit。",
        "support_arch": ["x86_64"],
        "support_env": ["CUDA"],
        "order": 5,
        "note": "仅适用于环境类型为「CUDA」的 x86_64 机器；离线模式需预置安装包。",
        "params": [
            {"name": "mode", "label": "安装模式", "type": "select",
             "options": [("online", "在线安装（需公网）"),
                         ("offline", "离线安装（安装包已预置）")],
             "default": "online"},
            {"name": "driver_dir", "label": "离线安装包目录", "type": "text",
             "placeholder": "留空使用脚本默认目录（仅离线模式需要）", "default": ""},
        ],
    },
    "flow_control": {
        "key": "flow_control",
        "task_type": "setup",
        "command": "flow-control",
        "label": "流控 / QoS 配置",
        "short": "PFC / ETS / DSCP",
        "description": "配置 RDMA 网卡流控（PFC / ETS / trust dscp），自动识别 Nvidia / Ascend 平台并采用对应参数。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "order": 6,
        "note": "多机 RDMA 组网必须配置，且需与交换机侧保持一致。",
        "params": [
            {"name": "kind", "label": "网卡厂商", "type": "select",
             "options": [("mlnx", "Mellanox（MLNX）"), ("1823", "1823 网卡")],
             "default": "mlnx"},
            {"name": "ifaces", "label": "1823 网卡接口列表", "type": "text",
             "placeholder": "空格分隔，仅 1823 需要，如 enp162s0f0 enp162s0f1", "default": ""},
        ],
    },

    # ======================= 故障修复 =======================
    "repair_check": {
        "key": "repair_check",
        "task_type": "repair",
        "label": "通用故障排查与修复",
        "short": "基础服务检查",
        "description": "对目标机执行只读排查：检查网络连通性、Docker/containerd 服务状态、关键驱动与磁盘空间，输出诊断结论并尝试恢复基础服务。",
        "support_arch": ["x86_64", "ARM64"],
        "support_env": None,
        "is_builtin": True,   # 内置实现（Python，不走脚本）
        "order": 7,
        "note": "只读排查为主，仅对停摆的基础服务执行 restart 恢复。",
    },
}


# ---------------------------------------------------------------------------
# 便捷函数
# ---------------------------------------------------------------------------
def get_kind(key: str) -> Optional[dict]:
    """按 key 取子类型定义，不存在返回 None"""
    return TASK_KINDS.get(key)


def kinds_for_task_type(task_type: str) -> List[dict]:
    """取某主类型下所有子类型定义（按 order 排序）"""
    keys = KINDS_BY_TASK_TYPE.get(task_type, [])
    return sorted((TASK_KINDS[k] for k in keys), key=lambda d: (d["order"], d["label"]))


def resolve_command(kind_key: str) -> Optional[str]:
    """取子类型对应的脚本子命令（内置实现返回 None）"""
    kind = get_kind(kind_key)
    if not kind or kind.get("is_builtin"):
        return None
    return kind.get("command")


def normalize_arch(arch: str) -> str:
    """把台账里的架构写法归一化为 x86_64 / ARM64"""
    arch = (arch or "").strip()
    alias = {"aarch64": "ARM64", "arm64": "ARM64", "amd64": "x86_64", "x64": "x86_64"}
    return alias.get(arch.lower(), arch)


def check_compatibility(kind_key: str, machine) -> str:
    """
    校验子类型与机器的兼容性，返回错误说明；兼容则返回空字符串。
    """
    kind = get_kind(kind_key)
    if kind is None:
        return f"未知的执行子类型：{kind_key}"

    arch = normalize_arch(machine.arch)
    if arch not in kind["support_arch"]:
        return (f"「{kind['label']}」不支持目标机架构 {machine.arch}"
                f"（支持：{'、'.join(kind['support_arch'])}）")

    support_env = kind.get("support_env")
    if support_env and (machine.env_type or "") not in support_env:
        return (f"「{kind['label']}」仅适用于环境类型为 "
                f"{'、'.join(support_env)} 的机器（当前为 {machine.env_type or '未设置'}）")

    # 非内置子类型必须有脚本子命令
    if not kind.get("is_builtin") and not kind.get("command"):
        return f"「{kind['label']}」未配置脚本子命令"
    return ""


def build_script_args(kind_key: str, params: dict) -> List[str]:
    """
    把任务参数转换成脚本命令行参数。
    只输出有值的参数；空值交给脚本默认行为。
    """
    kind = get_kind(kind_key)
    if not kind:
        return []
    params = params or {}
    args: List[str] = []

    for spec in kind.get("params") or []:
        name = spec["name"]
        value = params.get(name)
        if value is None or str(value).strip() == "":
            continue
        flag = "--" + name.replace("_", "-")
        args.extend([flag, str(value)])
    return args
