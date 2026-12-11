#!/bin/bash
# =============================================================================
# EnvPilot 环境预检·单文件运维脚本（原 scripts/01~07 七个模块合并版）
#
# 说明
# ----
# 原 scripts 目录下有 42 个文件（7 个模块 × 架构 / 厂商子目录的 run.sh、
# config.yaml、config_XX.yaml、README.md、vdbench 配置与辅助脚本）。
# 现将全部逻辑与配置内联到本文件，scripts/ 目录只保留这一个文件。
#
# 所有差异点改为「命令行参数 + 环境变量」，不再依赖任何外部配置文件：
#   架构      --arch x86|arm|auto      （auto 默认，按 uname -m 自动判断）
#   子类型    --kind <kind>            （flow_control 必填：mlnx|1823）
#   管理 IP   --ip  <x.x.x.x>          （network 默认取默认路由源地址）
#   主机名    --hostname <name>        （k8s 默认取当前主机名）
#   镜像源    --agent internal|huaweicloud （mirror 必填）
#   安装模式  --mode online|offline    （nvidia 默认 online）
#   网卡列表  --ifaces "a b c"         （qos1823 默认 enp162s0f0 enp162s0f1）
#   驱动包目录 --driver-dir <dir>      （离线模式默认脚本所在目录）
#
# 调用方（app/remote_exec.py）以环境变量传递参数，以 root 执行
# （目标机 SSH 账号通常非 root，需 sudo 才能写 /etc 与 systemd 单元）。
#
# 约定：退出码 0 表示成功，非 0 表示失败；stdout 即任务日志。
# =============================================================================

set -uo pipefail

# ---------------------------------------------------------------------------
# 全局参数（可被同名环境变量覆盖，命令行参数优先级最高）
# ---------------------------------------------------------------------------
ARCH="${ARCH:-}"
KIND="${KIND:-}"
CURRENT_IP="${CURRENT_IP:-}"
HOSTNAME_VALUE="${HOSTNAME_VALUE:-}"
AGENT="${AGENT:-}"
INSTALL_MODE="${INSTALL_MODE:-online}"
IFACES_STR="${IFACES:-}"
DRIVER_DIR="${DRIVER_DIR:-}"

# 共享常量
NFS_SERVER="192.168.3.6:/private"
MOUNT_POINT="/mnt/private"
SOURCE="$MOUNT_POINT/ci/package/env_precheck"
NETPLAN_DIR="/etc/netplan"
NETPLAN_TARGET="00-installer-config.yaml"
SYSCONFIG_DIR="/etc/sysconfig/network-scripts"

# ---------------------------------------------------------------------------
# 通用函数
# ---------------------------------------------------------------------------
log()   { echo "[INFO] $1"; }
warn()  { echo "[WARN] $1"; }
error() { echo "[ERROR] $1"; exit 1; }

has() { command -v "$1" >/dev/null 2>&1; }

usage() {
    cat <<'USAGE'
用法: envpilot.sh <command> [选项]

命令:
  network        网络配置（业务 IP + 路由）   --arch x86|arm  --ip <管理IP>
  mirror         镜像源配置                   --arch x86|arm  --agent internal|huaweicloud
  docker         Docker 离线安装               --arch x86|arm
  k8s            K8S 节点初始化                --arch x86|arm  --hostname <name>  --ip <本机IP>
  driver-mlnx    Mellanox OFED 驱动            --arch x86|arm
  driver-ascend  Ascend HDK 驱动 + 固件
  driver-1823    1823 网卡驱动 + 固件
  driver-nvidia  NVIDIA 驱动 + CUDA + Toolkit  --mode online|offline  --driver-dir <目录>
  flow-control   流控 / QoS 配置               --kind mlnx|1823
  bandwidth      vdbench 带宽 / IO 测试        --kind test|table

通用选项:
  --arch <x86|arm|auto>   目标机架构（默认 auto）  环境变量 ARCH
  --kind <v>              子类型（flow_control: mlnx|1823；bandwidth: test|table）
  --ip <x.x.x.x>          管理 IP                 环境变量 CURRENT_IP
  --hostname <name>       主机名                  环境变量 HOSTNAME_VALUE
  --agent <internal|huaweicloud>                  环境变量 AGENT
  --mode <online|offline>                         环境变量 INSTALL_MODE
  --driver-dir <目录>     离线安装包目录           环境变量 DRIVER_DIR
  --ifaces "a b"          1823 网卡 QoS 接口列表   环境变量 IFACES
  -h, --help              显示本帮助
USAGE
}

need_root() {
    if [ "$(id -u)" -ne 0 ]; then
        error "需要 root 权限执行（sudo envpilot.sh $COMMAND ...）"
    fi
}

detect_arch() {
    local a="${ARCH:-auto}"
    case "$a" in
        x86|x86_64|amd64) echo "x86" ;;
        arm|ARM64|arm64|aarch64) echo "arm" ;;
        auto|"")
            case "$(uname -m)" in
                x86_64|amd64) echo "x86" ;;
                aarch64|arm64) echo "arm" ;;
                *) error "无法识别系统架构：$(uname -m)，请显式指定 --arch" ;;
            esac
            ;;
        *) error "未知架构：$a（可选 x86 / arm / auto）" ;;
    esac
}

# NFS 挂载（幂等）；失败可用 ENVPILOT_SKIP_NFS=1 跳过
mount_nfs() {
    if [ "${ENVPILOT_SKIP_NFS:-0}" = "1" ]; then
        warn "已按 ENVPILOT_SKIP_NFS=1 跳过 NFS 挂载"
        return 0
    fi
    if mountpoint -q "$MOUNT_POINT" 2>/dev/null; then
        echo "NFS 已挂载：$MOUNT_POINT"
        return 0
    fi
    echo "挂载 NFS: $NFS_SERVER -> $MOUNT_POINT"
    mkdir -p "$MOUNT_POINT"
    if ! mount -t nfs -o vers=3,nolock,nocto,proto=tcp,nconnect=8 "$NFS_SERVER" "$MOUNT_POINT"; then
        error "NFS 挂载失败，请检查网络或服务器（可设置 ENVPILOT_SKIP_NFS=1 跳过并自行准备 $SOURCE）"
    fi
}

# 与旧 arm/network 脚本一致：NFS 上有 yq 则安装
ensure_yq() {
    if has yq; then
        return 0
    fi
    local src="$SOURCE/yq"
    if [ -f "$src" ]; then
        cp -f "$src" /usr/local/bin/yq
        chmod +x /usr/local/bin/yq
        log "yq 已安装到 /usr/local/bin/yq"
    else
        warn "未检测到 yq，且 $src 不存在（仅影响历史脚本习惯，本脚本不再依赖 yq）"
    fi
}

default_ip() {
    local ip=""
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}')
    [ -z "$ip" ] && ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    echo "$ip"
}

PKG_INSTALLED=0
# 安装系统包（apt / yum 自适应，尽量非交互，失败仅告警不中断）
pkg_install() {
    [ $# -eq 0 ] && return 0
    if has apt-get; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y "$@" \
            || warn "apt-get 安装失败（可能安装源未就绪）：$*"
    elif has dnf; then
        if ! { dnf install -y "$@" || dnf install -y --allowerasing "$@"; }; then
            warn "dnf 安装失败（可能安装源未就绪）：$*"
        fi
    elif has yum; then
        if ! { yum install -y "$@" || yum install -y --allowerasing "$@"; }; then
            warn "yum 安装失败（可能安装源未就绪）：$*"
        fi
    else
        warn "未识别包管理器，跳过安装：$*"
    fi
    PKG_INSTALLED=1
}

# apt/yum 刷新缓存（仅在本次安装过包时执行，避免镜像源未配置时长时间卡住）
refresh_pkg_cache() {
    if [ "$PKG_INSTALLED" -ne 1 ]; then
        return 0
    fi
    if has apt-get; then
        apt-get update -y || warn "apt-get update 失败"
    elif has dnf || has yum; then
        yum clean all >/dev/null 2>&1 || true
        yum makecache >/dev/null 2>&1 || warn "yum makecache 失败"
    fi
}

# =============================================================================
# 01  network  网络配置
#   x86 → netplan（按管理 IP 末段选择预置网卡规划表）
#   arm → sysconfig（按管理 IP 匹配网卡 IP 规划表）
# 建议在 BMC 控制台保持会话，配置错误可能导致 SSH 断开。
# =============================================================================
# x86 网卡规划表：一行一个节点，字段用 | 分隔
#   末段 | ens10f0 DNS 模式(0=监听本机地址,1=空) | 接口规划(; 分隔的 "接口 地址[/前缀] [MTU]")
NETPLAN_TABLE="
56|0|enp25s0f0np0 192.168.1.21/24,192.168.10.21/24;enp25s0f1np1 192.168.90.101/24 5500;enp57s0f0np0 192.168.1.22/24;enp57s0f1np1 192.168.90.102/24 5500;enp73s0f0np0 192.168.2.21/24;enp73s0f1np1 192.168.90.103/24 5500;enp90s0f0np0 192.168.2.22/24;enp90s0f1np1 192.168.90.104/24 5500;ens5f0np0 192.168.3.21/24;ens5f1np1 192.168.90.105/24 5500;ens6f0np0 192.168.4.22/24;ens6f1np1 192.168.90.108/24 5500;ens7f0np0 192.168.3.22/24;ens7f1np1 192.168.90.106/24 5500;ens8f0np0 192.168.4.21/24;ens8f1np1 192.168.90.107/24 5500;ens10f0 141.111.32.56/21;ens10f1 100.102.249.46/24
58|0|enp25s0f0np0 192.168.1.22/24;enp25s0f1np1 192.168.90.109/24 9000;enp57s0f0np0 192.168.2.22/24;enp57s0f1np1 192.168.90.110/24 9000;enp73s0f0np0 192.168.3.22/24;enp73s0f1np1 192.168.90.111/24 9000;enp90s0f0np0 192.168.4.22/24;enp90s0f1np1 192.168.90.112/24 9000;ens10f0 141.111.32.58/21;ens10f1 100.102.249.47/24;ens5f0np0 192.168.5.22/24;ens5f1np1 192.168.90.113/24 9000;ens6f0np0 192.168.6.22/24;ens6f1np1 192.168.90.116/24 9000;ens7f0np0 192.168.7.22/24;ens7f1np1 192.168.90.114/24 9000;ens8f0np0 192.168.8.22/24;ens8f1np1 192.168.90.115/24 9000
60|0|enp25s0f0np0 192.168.1.25/24,192.168.10.25/24;enp25s0f1np1 192.168.90.117/24;enp57s0f0np0 192.168.1.26/24;enp57s0f1np1 192.168.90.118/24;enp73s0f0np0 192.168.2.25/24;enp73s0f1np1 192.168.90.119/24;enp90s0f0np0 192.168.2.26/24;enp90s0f1np1 192.168.90.120/24;ens10f0 141.111.32.60/21;ens10f1 100.102.249.35/24;ens5f0np0 192.168.3.25/24;ens5f1np1 192.168.90.121/24;ens6f0np0 192.168.4.26/24;ens6f1np1 192.168.90.124/24;ens7f0np0 192.168.3.26/24;ens7f1np1 192.168.90.122/24;ens8f0np0 192.168.4.25/24;ens8f1np1 192.168.90.123/24
62|1|enp25s0f0np0 192.168.1.27/24,192.168.10.27/24 5500;enp25s0f1np1 192.168.90.125/24 5500;enp57s0f0np0 192.168.1.28/24 5500;enp57s0f1np1 192.168.90.126/24 5500;enp73s0f0np0 192.168.2.27/24 5500;enp73s0f1np1 192.168.90.127/24 5500;enp90s0f0np0 192.168.2.28/24 5500;enp90s0f1np1 192.168.90.128/24 5500;ens10f0 141.111.32.62/21;ens10f1 100.102.249.38/24;ens5f0np0 192.168.3.27/24 5500;ens5f1np1 192.168.90.129/24 5500;ens6f0np0 192.168.4.28/17 5500;ens6f1np1 192.168.90.132/24 5500;ens7f0np0 192.168.3.28/24 5500;ens7f1np1 192.168.90.130/24 5500;ens8f0np0 192.168.4.27/24 5500;ens8f1np1 192.168.90.131/24 5500
"

# arm 网卡规划表：一行一个节点
#   管理IP | "接口 地址[/前缀]" 逗号分隔（同一网卡多个地址 → IPADDR / IPADDR2 ...）
ARM_IFCFG_TABLE="
141.111.32.64|enp67s0f0np0 192.168.3.43/24,enp67s0f0np0 192.168.10.43/24,enp67s0f1np1 192.168.4.43/24,enp189s0f2 100.102.249.42/24
141.111.32.68|enp67s0f0np0 192.168.3.11/24,enp67s0f0np0 192.168.10.11/24,enp67s0f1np1 192.168.4.11/24,enp189s0f1 100.102.249.43/24
141.111.32.70|enp67s0f0np0 192.168.1.12/24,enp67s0f0np0 192.168.10.12/24,enp67s0f1np1 192.168.2.12/24,enp195s0f0np0 192.168.3.12/24,enp195s0f1np1 192.168.4.12/24,enp189s0f1 100.102.249.27/24
141.111.32.72|enp67s0f0np0 192.168.1.13/24,enp67s0f0np0 192.168.10.13/24,enp67s0f1np1 192.168.2.13/24,enp195s0f0np0 192.168.3.13/24,enp195s0f1np1 192.168.4.13/24,enp189s0f1 100.102.249.45/24
141.111.32.74|enp67s0f1np1 192.168.3.14/24,enp67s0f1np1 192.168.10.14/24,enp195s0f1np1 192.168.4.14/24,enp189s0f1 100.102.249.48/24
141.111.32.76|enp67s0f0np0 192.168.3.44/24,enp67s0f0np0 192.168.10.44/24,enp67s0f1np1 192.168.4.44/24,enp189s0f1 100.102.249.49/24
141.111.32.78|enp67s0f1np1 192.168.3.15/24,enp67s0f1np1 192.168.10.15/24,enp195s0f1np1 192.168.4.15/24,enp189s0f1 100.102.249.49/24
141.111.32.80|enp195s0f1np1 192.168.3.16/24,enp195s0f1np1 192.168.10.16/24,enp195s0f0np0 192.168.4.16/24,enp189s0f1 100.102.249.28/24
141.111.32.82|enp67s0f1np1 192.168.3.17/24,enp67s0f1np1 192.168.10.17/24,enp195s0f1np1 192.168.4.17/24,enp189s0f1 100.102.249.25/24
141.111.32.88|enp195s0f0np0 192.168.3.18/24,enp195s0f0np0 192.168.10.18/24,enp195s0f1np1 192.168.4.18/24,enp189s0f1 100.102.249.53/24
"

# 生成 netplan 配置
#   $1 = 末段  $2 = ens10f0 DNS 模式(0/1)  $3 = ";" 分隔的 "接口 地址[/前缀] [MTU]"
render_netplan() {
    local suffix="$1" dns_mode="$2" rules="$3"
    local entries=()
    IFS=';' read -r -a entries <<< "$rules"

    echo "# netplan 配置（由 scripts/envpilot.sh 生成，按管理 IP 末段 $suffix 匹配）"
    echo "network:"
    echo "  version: 2"
    echo "  renderer: networkd"
    echo "  ethernets:"
    local entry name addrs mtu first addr
    for entry in "${entries[@]}"; do
        [ -z "$entry" ] && continue
        name="${entry%% *}"
        addrs="${entry#* }"
        mtu=""
        # "接口 地址 [MTU]"：地址之后若还有一段则是 MTU
        if [ "$name" != "${entry#* }" ] && [[ "${entry#* }" == *" "* ]]; then
            mtu="${entry##* }"
            addrs="${entry#* }"
            addrs="${addrs% *}"
        fi
        first="${addrs%%,*}"
        first="${first%%/*}"
        echo "    $name:"
        echo "      addresses:"
        local a_list=()
        IFS=',' read -r -a a_list <<< "$addrs"
        for addr in "${a_list[@]}"; do
            [ -n "$addr" ] && echo "        - $addr"
        done
        [ -n "$mtu" ] && echo "      mtu: $mtu"
        case "$name" in
            ens10f0)
                echo "      routes:"
                echo "        - to: 141.0.0.0/8"
                echo "          via: 141.111.32.1"
                echo "      nameservers:"
                if [ "$dns_mode" = "0" ]; then
                    echo "        addresses:"
                    echo "          - $first"
                else
                    echo "        addresses: []"
                fi
                echo "      dhcp4: false"
                ;;
            ens10f1)
                echo "      routes:"
                echo "        - to: default"
                echo "          via: 100.102.249.1"
                echo "      nameservers:"
                echo "        addresses:"
                echo "          - 7.192.71.241"
                echo "          - 7.192.71.4"
                echo "          - 7.221.190.197"
                echo "        search: []"
                echo "      dhcp4: false"
                ;;
            *)
                echo "      nameservers:"
                echo "        addresses:"
                echo "          - $first"
                echo "      dhcp4: false"
                ;;
        esac
    done
}

cmd_network() {
    local arch="$1"
    if [ -z "$CURRENT_IP" ]; then
        CURRENT_IP="$(default_ip)"
        [ -n "$CURRENT_IP" ] && log "未指定 --ip，自动取默认路由源地址：$CURRENT_IP"
    fi
    [ -z "$CURRENT_IP" ] && error "未指定管理 IP（--ip 或环境变量 CURRENT_IP）"

    local suffix row="" line
    suffix="${CURRENT_IP##*.}"
    [[ "$suffix" =~ ^[0-9]+$ ]] || error "无法解析管理 IP 末段：$CURRENT_IP"

    if [ "$arch" = "x86" ]; then
        while IFS= read -r line; do
            [ -z "$line" ] && continue
            if [ "${line%%|*}" = "$suffix" ]; then
                row="$line"
                break
            fi
        done <<< "$NETPLAN_TABLE"
        [ -z "$row" ] && error "未找到管理 IP 末段 $suffix 对应的网卡规划（已内置：56 / 58 / 60 / 62）"

        local dns_mode rules
        dns_mode=$(cut -d'|' -f2 <<< "$row")
        rules=$(cut -d'|' -f3- <<< "$row")

        log "当前管理 IP: $CURRENT_IP（末段 $suffix，netplan 方案）"
        mkdir -p "$NETPLAN_DIR"
        render_netplan "$suffix" "$dns_mode" "$rules" > "$NETPLAN_DIR/$NETPLAN_TARGET"
        chmod 600 "$NETPLAN_DIR/$NETPLAN_TARGET"
        log "已写入 $NETPLAN_DIR/$NETPLAN_TARGET"
        log "正在执行 netplan apply ..."
        netplan apply || error "netplan apply 失败，请从 BMC 控制台检查 $NETPLAN_DIR/$NETPLAN_TARGET"
        log "网络配置已成功应用"
        return 0
    fi

    while IFS= read -r line; do
        [ -z "$line" ] && continue
        if [ "${line%%|*}" = "$CURRENT_IP" ]; then
            row="$line"
            break
        fi
    done <<< "$ARM_IFCFG_TABLE"
    [ -z "$row" ] && error "未找到管理 IP $CURRENT_IP 对应的网卡规划（已内置：.64/.68/.70/.72/.74/.76/.78/.80/.82/.88）"

    log "当前管理 IP: $CURRENT_IP（sysconfig 方案）"
    mkdir -p "$SYSCONFIG_DIR"

    local entries=() entry iface addr
    IFS=',' read -r -a entries <<< "${row#*|}"
    local -A IFACE_IPADDR=()
    local ifaces=()
    for entry in "${entries[@]}"; do
        [ -z "$entry" ] && continue
        iface="${entry%% *}"
        addr="${entry#* }"
        if [ -z "${IFACE_IPADDR[$iface]+x}" ]; then
            ifaces+=("$iface")
            IFACE_IPADDR["$iface"]=""
        fi
        IFACE_IPADDR["$iface"]+="$addr "
    done

    local need_restart=()
    for iface in "${ifaces[@]}"; do
        local cfg_file="$SYSCONFIG_DIR/ifcfg-$iface"
        [ -f "$cfg_file" ] || touch "$cfg_file"

        if [[ "$iface" == enp189* ]]; then
            sed -i '/^BOOTPROTO=/d;/^DEFROUTE=/d;/^ONBOOT=/d;/^IPADDR=/d;/^PREFIX=/d;/^GATEWAY=/d;/^DNS/d' "$cfg_file"
            {
                echo "BOOTPROTO=static"
                echo "DEFROUTE=yes"
                echo "ONBOOT=yes"
                echo "IPADDR=${IFACE_IPADDR[$iface]% }"
                echo "PREFIX=24"
                echo "GATEWAY=100.102.249.1"
                echo "DNS1=7.192.71.241"
                echo "DNS2=7.192.71.4"
                echo "DNS3=7.221.190.197"
            } >> "$cfg_file"

            # 默认路由统一由 enp189s0f0 之外的大网口承担（幂等）
            local enp189_cfg="$SYSCONFIG_DIR/ifcfg-enp189s0f0"
            if [ -f "$enp189_cfg" ]; then
                log "修改默认路由 enp189s0f0 DEFROUTE=no"
                sed -i '/^DEFROUTE=/d' "$enp189_cfg"
                echo "DEFROUTE=no" >> "$enp189_cfg"
            fi

            echo "141.0.0.0/8 via 141.111.32.1 dev enp189s0f0" > "$SYSCONFIG_DIR/route-enp189s0f0"

            ifdown enp189s0f0 2>/dev/null || true
            ifup enp189s0f0
        else
            sed -i '/^BOOTPROTO=/d;/^ONBOOT=/d;/^MTU=/d;/^IPADDR/d;/^PREFIX/d' "$cfg_file"
            {
                echo "BOOTPROTO=none"
                echo "ONBOOT=yes"
                echo "MTU=5500"
            } >> "$cfg_file"

            local idx=0 item ip mask ip_var prefix_var
            for item in ${IFACE_IPADDR[$iface]}; do
                idx=$((idx + 1))
                ip="${item%%/*}"
                if [[ "$item" == */* ]]; then
                    mask="${item##*/}"
                else
                    mask="24"
                fi
                ip_var="IPADDR"
                prefix_var="PREFIX"
                [ "$idx" -gt 1 ] && { ip_var="IPADDR$idx"; prefix_var="PREFIX$idx"; }
                echo "$ip_var=$ip" >> "$cfg_file"
                echo "$prefix_var=$mask" >> "$cfg_file"
            done
        fi
        need_restart+=("$iface")
    done

    log "开始重启接口..."
    for iface in "${need_restart[@]}"; do
        [ "$iface" = "enp189s0f0" ] && continue
        if ip link show "$iface" >/dev/null 2>&1; then
            log "重启接口 $iface"
            ifdown "$iface" 2>/dev/null || true
            ifup "$iface"
        fi
    done
    log "=== 网络配置完成 ==="
}

# =============================================================================
# 02  mirror  镜像源配置
#   x86 → apt（Ubuntu jammy）
#   arm → yum（openEuler 22.03-LTS aarch64）
# =============================================================================
APT_REPO_FILE="/etc/apt/sources.list"
YUM_REPO_FILE="/etc/yum.repos.d/openEuler.repo"

write_apt_sources() {
    local base="$1"
    {
        echo "# See http://help.ubuntu.com/community/UpgradeNotes for how to upgrade to newer versions of the distribution."
        echo "deb $base/ubuntu/ jammy main restricted"
        echo "# deb-src $base/ubuntu/ jammy main restricted"
        echo ""
        echo "## Major bug fix updates produced after the final release of the distribution."
        echo "deb $base/ubuntu/ jammy-updates main restricted"
        echo "# deb-src $base/ubuntu/ jammy-updates main restricted"
        echo ""
        echo "## Universe"
        echo "deb $base/ubuntu/ jammy universe"
        echo "# deb-src $base/ubuntu/ jammy universe"
        echo "deb $base/ubuntu/ jammy-updates universe"
        echo "# deb-src $base/ubuntu/ jammy-updates universe"
        echo ""
        echo "## Multiverse"
        echo "deb $base/ubuntu/ jammy multiverse"
        echo "# deb-src $base/ubuntu/ jammy multiverse"
        echo "deb $base/ubuntu/ jammy-updates multiverse"
        echo "# deb-src $base/ubuntu/ jammy-updates multiverse"
        echo ""
        echo "## Backports"
        echo "deb $base/ubuntu/ jammy-backports main restricted universe multiverse"
        echo "# deb-src $base/ubuntu/ jammy-backports main restricted universe multiverse"
        echo ""
        echo "## Security updates"
        echo "deb $base/ubuntu/ jammy-security main restricted"
        echo "# deb-src $base/ubuntu/ jammy-security main restricted"
        echo "deb $base/ubuntu/ jammy-security universe"
        echo "# deb-src $base/ubuntu/ jammy-security universe"
        echo "deb $base/ubuntu/ jammy-security multiverse"
        echo "# deb-src $base/ubuntu/ jammy-security multiverse"
    } > "$APT_REPO_FILE"
}

write_yum_repo() {
    local base="$1"
    {
        echo "[openEuler-everything]"
        echo "name=openEuler-everything"
        echo "baseurl=$base/openeuler/openEuler-22.03-LTS/everything/aarch64/"
        echo "enabled=1"
        echo "gpgcheck=0"
        echo "gpgkey=$base/openeuler/openEuler-22.03-LTS/everything/aarch64/RPM-GPG-KEY-openEuler"
        echo ""
        echo "[openEuler-EPOL]"
        echo "name=openEuler-epol"
        echo "baseurl=$base/openeuler/openEuler-22.03-LTS/EPOL/main/aarch64/"
        echo "enabled=1"
        echo "gpgcheck=0"
        echo ""
        echo "[openEuler-update]"
        echo "name=openEuler-update"
        echo "baseurl=$base/openeuler/openEuler-22.03-LTS/update/aarch64/"
        echo "enabled=1"
        echo "gpgcheck=0"
    } > "$YUM_REPO_FILE"
}

cmd_mirror() {
    local arch="$1"
    need_root
    [ -z "$AGENT" ] && error "未指定镜像源（--agent internal|huaweicloud 或环境变量 AGENT）"
    case "$AGENT" in
        internal|huaweicloud) ;;
        *) error "未知镜像源：$AGENT（仅支持 internal 或 huaweicloud）" ;;
    esac
    log "当前镜像源: $AGENT"

    if [ "$arch" = "x86" ]; then
        if [ "$AGENT" = "internal" ]; then
            log "配置 internal 镜像源"
            write_apt_sources "http://mirrors.tools.huawei.com"
        else
            log "配置 huaweicloud 镜像源"
            write_apt_sources "http://mirrors.huaweicloud.com"
        fi
        log "镜像源已写入 $APT_REPO_FILE"
        log "正在刷新 apt 缓存..."
        apt update
        log "镜像源配置完成"
        return 0
    fi

    mkdir -p "$(dirname "$YUM_REPO_FILE")"
    if [ "$AGENT" = "internal" ]; then
        log "配置 internal 镜像源"
        write_yum_repo "http://mirrors.tools.huawei.com"
    else
        log "配置 huaweicloud 镜像源"
        write_yum_repo "https://mirrors.huaweicloud.com"
    fi
    log "镜像源已写入 $YUM_REPO_FILE"
    log "正在刷新 yum 缓存..."
    yum clean all
    yum makecache
    log "镜像源配置完成"
}

# =============================================================================
# 03  docker  Docker 离线安装（x86 / arm 自适应）
# =============================================================================
cmd_docker() {
    need_root
    mount_nfs

    if has docker; then
        log "检测到已安装 Docker："
        docker --version
        return 0
    fi

    log "未检测到 Docker，开始检查安装环境..."
    local arch_name tgz
    arch_name="$(uname -m)"
    log "当前系统架构：$arch_name"
    case "$arch_name" in
        x86_64|amd64) tgz="$SOURCE/docker-24.0.9-x86.tgz" ;;
        aarch64|arm64) tgz="$SOURCE/docker-24.0.9-arm.tgz" ;;
        *) error "Unsupported architecture: $arch_name" ;;
    esac

    [ -f "$tgz" ] || error "Docker 安装包不存在：$tgz"
    log "找到安装包：$tgz"

    local work_dir
    work_dir=$(mktemp -d /tmp/envpilot-docker-XXXXXX)
    log "解压 Docker 到 $work_dir ..."
    tar -xzvf "$tgz" -C "$work_dir" || error "解压 Docker 安装包失败"

    log "复制 Docker 二进制文件..."
    cp -f "$work_dir"/docker/* /usr/bin/ || error "复制 Docker 二进制失败"

    log "验证 Docker..."
    docker --version

    log "配置 systemd 服务..."
    cat > /etc/systemd/system/docker.service <<EOF
[Unit]
Description=Docker Application Container Engine
Documentation=https://docs.docker.com
After=network-online.target firewalld.service
Wants=network-online.target

[Service]
Type=notify
ExecStart=/usr/bin/dockerd --data-root=/data/docker
ExecReload=/bin/kill -s HUP \$MAINPID
TimeoutSec=0
Restart=on-failure
StartLimitBurst=3
StartLimitInterval=60s

[Install]
WantedBy=multi-user.target
EOF

    log "创建 Docker 数据目录..."
    mkdir -p /data/docker
    chown root:root /data/docker

    log "启动 Docker 服务..."
    systemctl daemon-reload
    systemctl enable --now docker

    if ! getent group docker >/dev/null; then
        groupadd docker
    fi
    # sudo 环境下 $USER 为 root，优先取 SUDO_USER 得到真实登录用户
    local target_user="${SUDO_USER:-${USER:-}}"
    if [ -n "$target_user" ] && [ "$target_user" != "root" ]; then
        usermod -aG docker "$target_user"
        log "已将用户 $target_user 加入 docker 组（重新登录生效）"
    else
        log "当前为 root 用户，跳过 docker 组配置"
    fi

    log "Docker 服务已启动成功"
    log "============ 安装完成 ============"
}

# =============================================================================
# 04  k8s  K8S 节点初始化（幂等）
#   x86 → runc / containerd 二进制来自 NFS，kube 组件从 NFS 或脚本目录取
#   arm → yum 安装 kube 组件，Ascend 容器运行时按需安装
# =============================================================================
CONTAINERD_SVC_ARGS="--config /etc/containerd/config.toml"
CONTAINERD_LIMIT_NOFILE="infinity"

common_k8s_hardening() {
    local arch="$1"
    if systemctl is-active firewalld >/dev/null 2>&1; then
        systemctl stop firewalld
    fi
    systemctl disable firewalld >/dev/null 2>&1 || true
    log "防火墙处理完成"

    iptables -F || true
    log "iptables 已清空"

    if [ -f /etc/selinux/config ]; then
        sed -i 's/SELINUX=enforcing/SELINUX=disabled/' /etc/selinux/config || true
        setenforce 0 >/dev/null 2>&1 || true
    fi
    log "SELinux 已处理"

    swapoff -a || true
    sed -ri 's/^[^#].*swap.*/#&/' /etc/fstab || true
    log "swap 已关闭"

    local cur
    cur="$(hostname)"
    if [ "$cur" != "$HOSTNAME_VALUE" ]; then
        hostnamectl set-hostname "$HOSTNAME_VALUE"
    fi
    log "主机名已设置：$HOSTNAME_VALUE"

    cat > /etc/modules-load.d/k8s.conf <<EOF
overlay
br_netfilter
EOF
    modprobe overlay || true
    modprobe br_netfilter || true

    cat > /etc/sysctl.d/99-k8s.conf <<EOF
net.bridge.bridge-nf-call-ip6tables = 1
net.bridge.bridge-nf-call-iptables = 1
net.ipv4.ip_forward = 1
fs.inotify.max_user_watches = 1048576
fs.inotify.max_user_instances = 8192
fs.inotify.max_queued_events = 32768
net.core.somaxconn = 32768
net.ipv4.tcp_max_syn_backlog = 32768
net.ipv4.tcp_syncookies = 1
net.ipv4.conf.all.rp_filter=0
net.ipv4.conf.default.rp_filter=0
EOF

    if [ "$arch" = "arm" ]; then
        cat > /etc/sysctl.d/99-hugepages.conf <<EOF
vm.nr_hugepages=16384
EOF
        sed -i 's/^net.ipv4.ip_forward=0/# net.ipv4.ip_forward=0/' /etc/sysctl.conf || true
    fi

    sysctl --system >/dev/null
    log "内核参数已优化"

    timedatectl set-timezone Asia/Shanghai || warn "设置时区失败"
}

install_chrony() {
    local arch="$1"
    if [ "$arch" = "arm" ]; then
        if ! rpm -q chrony >/dev/null 2>&1 && ! has chronyd; then
            pkg_install chrony
        fi
    else
        if ! has chronyd; then
            pkg_install chrony
        fi
    fi
    refresh_pkg_cache

    local conf="/etc/chrony.conf"
    [ -d /etc/chrony ] && conf="/etc/chrony/chrony.conf"
    if [ "$arch" = "x86" ]; then
        cat > "$conf" <<EOF
server ${CURRENT_IP:-127.0.0.1} iburst
local stratum 5
allow 141.111.32.0/21
bindaddress 0.0.0.0
bindcmdaddress 0.0.0.0
keyfile /etc/chrony.keys
driftfile /var/lib/chrony/drift
rtcsync
makestep 1.0 -1
maxdistance 10.0
logdir /var/log/chrony
EOF
    else
        cat > "$conf" <<EOF
server ${CURRENT_IP:-127.0.0.1} iburst
allow 141.111.32.0/21
driftfile /var/lib/chrony/drift
rtcsync
makestep 1.0 -1
EOF
    fi

    systemctl enable chronyd >/dev/null 2>&1 || true
    systemctl restart chronyd 2>/dev/null || systemctl restart chrony 2>/dev/null \
        || warn "chronyd 重启失败，请手动检查"
    log "时间同步已配置"
}

install_containerd() {
    local tar_file="$1" hugetlb="$2"
    tar Cxzvf /usr/local "$tar_file" || error "解压 containerd 失败：$tar_file"
    mkdir -p /etc/containerd /opt/cni/bin
    if [ ! -f /etc/containerd/config.toml ]; then
        containerd config default > /etc/containerd/config.toml
    fi
    sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
    sed -i 's|sandbox_image =.*|sandbox_image = "registry.aliyuncs.com/google_containers/pause:3.9"|' /etc/containerd/config.toml
    # ARM（Ascend）场景需开启 hugetlb controller
    if [ "$hugetlb" = "1" ]; then
        sed -i 's/^\(\s*disable_hugetlb_controller\s*=\s*\)true/\1false/' /etc/containerd/config.toml || true
    fi
}

write_containerd_service() {
    cat > /etc/systemd/system/containerd.service <<EOF
[Unit]
Description=containerd container runtime
After=network.target

[Service]
ExecStart=/usr/local/bin/containerd $CONTAINERD_SVC_ARGS
Restart=always
RestartSec=5
LimitNOFILE=$CONTAINERD_LIMIT_NOFILE
Delegate=yes
KillMode=process
OOMScoreAdjust=-999

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --now containerd
    log "containerd 已启动"
}

install_kube_tools() {
    local arch="$1"
    if [ "$arch" = "x86" ]; then
        if ! has kubeadm; then
            pkg_install conntrack socat
            refresh_pkg_cache
            local bin
            for bin in kubeadm kubelet kubectl; do
                if [ -f "$SOURCE/$bin" ]; then
                    chmod +x "$SOURCE/$bin"
                    mv -f "$SOURCE/$bin" /usr/bin/
                elif [ -f "./$bin" ]; then
                    chmod +x "./$bin"
                    mv -f "./$bin" /usr/bin/
                else
                    warn "未找到 $bin 二进制，请确认已放入 $SOURCE 或脚本目录"
                fi
            done
        fi
        systemctl enable kubelet
    else
        pkg_install kubelet kubeadm kubectl
        refresh_pkg_cache
        local nerdctl_tgz="$SOURCE/nerdctl-2.2.0-linux-arm64.tar.gz"
        if [ -f "$nerdctl_tgz" ]; then
            tar -C /usr/local/bin -xzf "$nerdctl_tgz" || warn "nerdctl 解压失败"
        else
            warn "未找到 nerdctl 安装包：$nerdctl_tgz"
        fi
        systemctl enable kubelet >/dev/null 2>&1 || true
    fi
    log "kube 组件已处理"
}

cmd_k8s() {
    local arch="$1"
    need_root
    mount_nfs

    if [ -z "$HOSTNAME_VALUE" ]; then
        HOSTNAME_VALUE="$(hostname)"
        log "未指定 --hostname，沿用当前主机名：$HOSTNAME_VALUE"
    fi
    [ -z "$CURRENT_IP" ] && CURRENT_IP="$(default_ip)"
    log "读取配置："
    log "hostname: $HOSTNAME_VALUE"
    log "current_ip: ${CURRENT_IP:-（未识别）}"

    common_k8s_hardening "$arch"
    install_chrony "$arch"

    if [ "$arch" = "x86" ]; then
        log "===================== K8S 节点初始化（x86 幂等版） ====================="
        if [ ! -f /usr/local/sbin/runc ]; then
            local runc_src="$SOURCE/runc.amd64"
            if [ -f "$runc_src" ]; then
                chmod +x "$runc_src"
                install -m 755 "$runc_src" /usr/local/sbin/runc
            else
                warn "未找到 runc 安装文件：$runc_src，跳过（已安装 runc 可忽略）"
            fi
        fi
        log "runc 已处理"

        if [ ! -f /usr/local/bin/containerd ]; then
            local tar_file="$SOURCE/containerd-1.7.29-linux-amd64.tar.gz"
            [ -f "$tar_file" ] || error "未找到 containerd 安装包：$tar_file"
            install_containerd "$tar_file" 0
        else
            mkdir -p /etc/containerd /opt/cni/bin
            [ -f /etc/containerd/config.toml ] || containerd config default > /etc/containerd/config.toml
        fi

        if has nvidia-ctk; then
            nvidia-ctk runtime configure --runtime=containerd
            log "已配置 GPU runtime"
        fi

        CONTAINERD_SVC_ARGS="--config /etc/containerd/config.toml"
        CONTAINERD_LIMIT_NOFILE="infinity"
        write_containerd_service
        install_kube_tools x86

        local s
        for s in "$SOURCE/k8s-node-registry-init.sh" "$SOURCE/load_all_images.sh"; do
            if [ -f "$s" ]; then
                chmod +x "$s"
                bash "$s" || warn "执行失败（已忽略）：$s"
            else
                warn "未找到脚本：$s"
            fi
        done
        echo ""
        echo "下一步操作："
        echo "1. 登录主节点 141.111.32.66"
        echo "2. 执行： kubeadm token create --print-join-command"
        echo "3. 将输出结果追加： --cri-socket unix:///run/containerd/containerd.sock"
        echo "4. 在本节点执行完整 join 命令"
    else
        log "==================== K8S 节点初始化（arm 幂等模式） ===================="
        local runc_file="$SOURCE/runc.arm64"
        if [ ! -f /usr/local/sbin/runc ]; then
            if [ -f "$runc_file" ]; then
                chmod +x "$runc_file"
                install -m 755 "$runc_file" /usr/local/sbin/runc
            else
                warn "未找到 runc 安装文件：$runc_file，跳过"
            fi
        fi
        log "runc 已处理"

        if [ ! -f /usr/local/bin/containerd ]; then
            local tar_file="$SOURCE/containerd-1.7.29-linux-arm64.tar.gz"
            [ -f "$tar_file" ] || error "未找到 containerd 安装包：$tar_file"
            install_containerd "$tar_file" 1
        else
            mkdir -p /etc/containerd /opt/cni/bin
            [ -f /etc/containerd/config.toml ] || containerd config default > /etc/containerd/config.toml
            sed -i 's/^\(\s*disable_hugetlb_controller\s*=\s*\)true/\1false/' /etc/containerd/config.toml || true
        fi

        CONTAINERD_SVC_ARGS=""
        CONTAINERD_LIMIT_NOFILE="1048576"
        write_containerd_service

        local ascend_run
        ascend_run=$(ls "$SOURCE"/Ascend-docker-runtime_*.run 2>/dev/null | head -n 1 || true)
        if [ -n "$ascend_run" ] && [ -f "$ascend_run" ]; then
            if ! grep -q "ascend" /etc/containerd/config.toml 2>/dev/null; then
                chmod +x "$ascend_run"
                "$ascend_run" --install --install-scene=containerd || warn "Ascend runtime 安装失败"
            fi
            log "Ascend runtime 已处理"
        else
            warn "未找到 Ascend docker runtime 安装包，跳过"
        fi

        cat > /etc/crictl.yaml <<EOF
runtime-endpoint: unix:///run/containerd/containerd.sock
image-endpoint: unix:///run/containerd/containerd.sock
timeout: 10
debug: false
EOF

        install_kube_tools arm

        local img_dir="${ENVPILOT_ARM_IMAGE_DIR:-/mnt/private/y00961166-yulei136/arm-k8s-install-package/images}"
        if [ -d "$img_dir" ]; then
            (cd "$img_dir" && ./load_all_images.sh || true)
            (cd "$img_dir" && ./k8s-node-registry-init.sh || true)
        else
            warn "未找到镜像目录：$img_dir（可用 ENVPILOT_ARM_IMAGE_DIR 指定）"
        fi

        mkdir -p /var/log/mindx-dl/devicePlugin /var/log/mindx-dl/npu-exporter
        echo ""
        echo "请在主节点执行获取加入命令："
        echo "kubeadm token create --print-join-command"
        echo ""
        echo "在本节点执行时末尾加参数："
        echo "--cri-socket unix:///run/containerd/containerd.sock"
    fi

    log "===================== 初始化完成 ====================="
}

# =============================================================================
# 05  driver  驱动安装
# =============================================================================
DRIVER_MLNX_PKG="IB_NIC-CX4_CX4Lx_CX5_CX6-openEuler22.03-mlx5_core-5.8-1.1.2-aarch64.tgz"
DRIVER_1823_SDK="SDK_LINUX-17.6.8.1-BCLinux21.10-aarch64.tar.gz"
DRIVER_1823_FW="NIC-FW-17.6.8.1.tar.gz"
DRIVER_ASCEND_DRIVER="Ascend-hdk-910b-npu-driver_25.2.3_linux-aarch64.run"
DRIVER_ASCEND_FIRMWARE="Ascend-hdk-910b-npu-firmware_7.7.0.10.220.run"

cmd_driver_mlnx() {
    need_root
    mount_nfs
    log "开始检查 MLNX OFED 驱动安装包..."
    local pkg="$SOURCE/$DRIVER_MLNX_PKG"
    [ -f "$pkg" ] || error "未找到 MLNX OFED 驱动安装包: $pkg"
    log "检测到驱动包: $pkg"

    local work_dir extract_dir
    work_dir=$(mktemp -d /tmp/envpilot-mlnx-XXXXXX)
    log "解压驱动包到 $work_dir ..."
    tar -zvxf "$pkg" -C "$work_dir" || error "解压驱动包失败"

    extract_dir=$(tar -tzf "$pkg" | head -1 | cut -f1 -d"/")
    [ -d "$work_dir/$extract_dir" ] || error "解压目录识别失败: $work_dir/$extract_dir"
    cd "$work_dir/$extract_dir" || error "进入解压目录失败"

    log "开始安装 MLNX OFED 驱动..."
    pkg_install gdb-headless patch lsof rpm-build python3-devel python3-unversioned-command \
        pciutils-devel tcsh fuse-devel createrepo rsync
    refresh_pkg_cache

    chmod +x mlnxofedinstall
    ./mlnxofedinstall --with-nfsrdma --without-fw-update --force --add-kernel-support \
        || error "mlnxofedinstall 执行失败"

    log "执行 dracut -f ..."
    dracut -f || warn "dracut 执行失败，可忽略（部分系统无此命令）"

    if [ -f /etc/init.d/openibd ]; then
        log "重启 openibd 服务..."
        /etc/init.d/openibd restart || warn "openibd 重启失败"
    else
        warn "openibd 服务未找到，可能已使用 systemd 管理"
    fi

    if has ofed_info; then
        ofed_info -s
        log "驱动安装完成"
    else
        warn "未检测到 ofed_info 命令，请确认安装是否成功"
    fi
    echo "安装完成，建议重启服务器以生效：reboot"
}

cmd_driver_ascend() {
    need_root
    mount_nfs

    if has npu-smi && npu-smi info >/dev/null 2>&1; then
        log "检测到已安装 NPU 驱动："
        npu-smi -v 2>/dev/null | grep -E "version" || true
        log "驱动已存在。"
        return 0
    fi
    log "未检测到已安装驱动，准备开始安装流程..."

    local driver_file="$SOURCE/$DRIVER_ASCEND_DRIVER"
    local fw_file="$SOURCE/$DRIVER_ASCEND_FIRMWARE"
    if [ ! -f "$driver_file" ] || [ ! -f "$fw_file" ]; then
        error "未检测到驱动文件（Driver: $driver_file，Firmware: $fw_file），请确认已放入 $SOURCE"
    fi
    log "检测到驱动文件："
    log "  Driver:   $driver_file"
    log "  Firmware: $fw_file"

    log "安装必备依赖..."
    pkg_install make dkms gcc net-tools "kernel-headers-$(uname -r)" "kernel-devel-$(uname -r)"
    refresh_pkg_cache

    if ! getent group HwHiAiUser >/dev/null; then
        log "创建 HwHiAiUser 用户组"
        groupadd HwHiAiUser
    fi
    if ! id HwHiAiUser >/dev/null 2>&1; then
        log "创建 HwHiAiUser 用户"
        useradd -g HwHiAiUser -d /home/HwHiAiUser -m HwHiAiUser -s /bin/bash
    fi

    log "校验安装包完整性..."
    chmod +x "$driver_file" "$fw_file"
    "$driver_file" --check || error "驱动包完整性校验失败"

    log "开始安装驱动..."
    "$driver_file" --full --install-for-all || error "驱动安装失败"

    log "开始安装固件..."
    "$fw_file" --full || error "固件安装失败"
    "$fw_file" --check || warn "固件校验未通过，请手动检查"

    if has npu-smi; then
        npu-smi info || warn "npu-smi 执行异常，请手动检查"
    else
        warn "未检测到 npu-smi，请确认驱动是否正确安装"
    fi
    log "NPU 驱动安装流程完成"
}

cmd_driver_1823() {
    need_root
    mount_nfs

    pkg_install "rdma-core*"
    refresh_pkg_cache

    local driver_pkg="$SOURCE/$DRIVER_1823_SDK"
    local fw_pkg="$SOURCE/$DRIVER_1823_FW"
    [ -f "$driver_pkg" ] || error "未找到驱动安装包: $driver_pkg"
    [ -f "$fw_pkg" ] || error "未找到固件安装包: $fw_pkg"
    log "找到驱动包: $driver_pkg"
    log "找到固件包: $fw_pkg"

    local work_dir driver_dir fw_dir
    work_dir=$(mktemp -d /tmp/envpilot-1823-XXXXXX)

    log "开始安装 1823 驱动..."
    tar -zxvf "$driver_pkg" -C "$work_dir" || error "解压驱动包失败"
    driver_dir=$(tar -tf "$driver_pkg" | head -n1 | cut -d/ -f1)
    [ -d "$work_dir/$driver_dir" ] || error "驱动解压目录不存在: $work_dir/$driver_dir"
    ( cd "$work_dir/$driver_dir" && chmod +x install.sh && ./install.sh roce ) \
        || error "1823 驱动安装失败"
    log "驱动安装完成"

    log "开始升级 1823 固件..."
    tar -zxvf "$fw_pkg" -C "$work_dir" || error "解压固件包失败"
    fw_dir=$(tar -tf "$fw_pkg" | head -n1 | cut -d/ -f1)
    [ -d "$work_dir/$fw_dir" ] || error "固件解压目录不存在: $work_dir/$fw_dir"
    ( cd "$work_dir/$fw_dir" && chmod +x install.sh && ./install.sh ) \
        || error "固件升级失败"
    log "固件升级完成"

    if has hinicadm3; then
        log "当前固件版本信息："
        hinicadm3 version -i hinic0 || true
    else
        log "未检测到 hinicadm3 工具，跳过版本查询"
    fi
    echo "安装完成！请执行 reboot 使固件生效"
}

# NVIDIA 离线包的文件名前缀（KEY:前缀）
NVIDIA_OFFLINE_PREFIXES=(
    "NVIDIA_DRIVER:NVIDIA-Linux-x86_64"
    "CUDA_TOOLKIT:cuda_"
    "FABRIC_MANAGER:nvidia-fabricmanager"
    "LIBNVIDIA_CONTAINER:libnvidia-container1"
    "LIBNVIDIA_CONTAINER_TOOLS:libnvidia-container-tools"
    "CONTAINER_TOOLKIT_BASE:nvidia-container-toolkit-base"
    "CONTAINER_TOOLKIT:nvidia-container-toolkit"
)
# 在线安装的下载地址与包名
NVIDIA_DRIVER_URL="https://cn.download.nvidia.com/tesla/570.211.01/NVIDIA-Linux-x86_64-570.211.01.run"
NVIDIA_DRIVER_NAME="NVIDIA-Linux-x86_64-570.211.01.run"
NVIDIA_CUDA_URL="https://developer.download.nvidia.com/compute/cuda/12.8.0/local_installers/cuda_12.8.0_570.86.10_linux.run"
NVIDIA_CUDA_NAME="cuda_12.8.0_570.86.10_linux.run"
NVIDIA_FM_URL="https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/nvidia-fabricmanager-570_570.211.01-1_amd64.deb"
NVIDIA_FM_NAME="nvidia-fabricmanager-570_570.211.01-1_amd64.deb"
NVIDIA_TOOLKIT_VERSION="1.18.2-1"

nouveau_disabled() {
    local conf="/etc/modprobe.d/blacklist-nouveau.conf"
    if lsmod 2>/dev/null | grep -iq nouveau; then
        return 1
    fi
    if [ -f "$conf" ] && grep -q "blacklist nouveau" "$conf" && grep -q "options nouveau modeset=0" "$conf"; then
        return 0
    fi
    return 1
}

# 离线安装文件检查：在目录中按前缀查找，输出 "KEY=文件路径" 行；缺文件时返回 1
NVIDIA_OFFLINE_FOUND=""
nvidia_scan_offline() {
    local dir="$1" item key prefix matched missing=0 f
    NVIDIA_OFFLINE_FOUND=""
    for item in "${NVIDIA_OFFLINE_PREFIXES[@]}"; do
        key="${item%%:*}"
        prefix="${item#*:}"
        matched=""
        while IFS= read -r f; do
            [ -z "$f" ] && continue
            case "$(basename "$f")" in
                "$prefix"*) matched="$f"; break ;;
            esac
        done <<< "$(find "$dir" -maxdepth 1 -type f 2>/dev/null | sort)"
        if [ -n "$matched" ]; then
            echo "找到 $key 文件: $matched"
            NVIDIA_OFFLINE_FOUND+="$key=$matched"$'\n'
        else
            echo "缺少 $key 文件: 前缀 '$prefix'"
            missing=$((missing + 1))
        fi
    done
    if [ "$missing" -gt 0 ]; then
        echo "错误：离线安装缺少 $missing 个文件，请将安装包放入 $dir 后重试"
        return 1
    fi
    return 0
}

cmd_driver_nvidia() {
    need_root
    case "$INSTALL_MODE" in
        online|offline) ;;
        *) error "无效的安装模式 '$INSTALL_MODE'，请使用 'online' 或 'offline'" ;;
    esac
    log "安装模式: $INSTALL_MODE"

    local driver_dir="${DRIVER_DIR:-$SCRIPT_DIR}"
    if [ "$INSTALL_MODE" = "offline" ]; then
        log "开始离线安装模式文件检查..."
        nvidia_scan_offline "$driver_dir" || exit 1
        log "离线文件检查通过"
    fi
    # 平台远程执行为非交互环境，不再 read 等待 y/n 确认

    local conf="/etc/modprobe.d/blacklist-nouveau.conf"
    if ! nouveau_disabled; then
        log "正在禁用 nouveau 驱动..."
        if [ ! -f "$conf" ] || ! grep -q "blacklist nouveau" "$conf"; then
            cat > "$conf" <<EOF
blacklist nouveau
options nouveau modeset=0
EOF
            update-initramfs -u || warn "更新 initramfs 失败"
            log "已更新 initramfs"
        fi
        if lsmod 2>/dev/null | grep -iq nouveau; then
            echo "**********************************************"
            echo "需要重启系统以完成 nouveau 禁用，请执行 reboot 后再次运行"
            echo "**********************************************"
            exit 1
        fi
        log "nouveau 驱动已成功禁用"
    else
        log "nouveau 驱动已禁用（未加载且配置文件存在）"
    fi

    if systemctl is-enabled unattended-upgrades >/dev/null 2>&1; then
        log "关闭自动更新..."
        systemctl disable unattended-upgrades || warn "关闭自动更新失败"
    fi

    log "执行系统检查..."
    lsb_release -a 2>/dev/null || true
    uname -a

    log "安装基础工具..."
    pkg_install build-essential dkms git curl wget htop pciutils numactl net-tools ethtool python3-pip
    refresh_pkg_cache

    log "执行硬件检查..."
    lscpu 2>/dev/null | head -20 || true
    if has numactl; then numactl -H | head -20 || true; fi
    lspci 2>/dev/null | grep -i nvidia || echo "未检测到 NVIDIA GPU"

    local driver_file cuda_file fm_file
    if ! has nvidia-smi; then
        log "安装 NVIDIA 驱动..."
        if [ "$INSTALL_MODE" = "offline" ]; then
            driver_file=$(sed -n 's/^NVIDIA_DRIVER=//p' <<< "$NVIDIA_OFFLINE_FOUND")
            log "使用离线驱动文件: $driver_file"
        else
            driver_file="$driver_dir/$NVIDIA_DRIVER_NAME"
            log "下载驱动..."
            wget --no-check-certificate -O "$driver_file" "$NVIDIA_DRIVER_URL" || error "下载驱动失败"
        fi
        [ -f "$driver_file" ] || error "驱动文件 $driver_file 不存在"
        chmod +x "$driver_file"
        echo "注意：安装过程中可能需要交互操作"
        "$driver_file" --silent || "$driver_file" || error "NVIDIA 驱动安装失败"
    else
        log "NVIDIA 驱动已安装"
    fi

    log "验证驱动安装:"
    ls -l /dev/nvidia* 2>/dev/null || echo "NVIDIA 设备文件不存在"
    nvidia-smi || error "nvidia-smi 执行失败"

    if ! has nvcc; then
        log "安装 CUDA Toolkit..."
        if [ "$INSTALL_MODE" = "offline" ]; then
            cuda_file=$(sed -n 's/^CUDA_TOOLKIT=//p' <<< "$NVIDIA_OFFLINE_FOUND")
            log "使用离线 CUDA 文件: $cuda_file"
        else
            cuda_file="$driver_dir/$NVIDIA_CUDA_NAME"
            log "下载 CUDA..."
            wget -O "$cuda_file" "$NVIDIA_CUDA_URL" || error "下载 CUDA 失败"
        fi
        [ -f "$cuda_file" ] || error "CUDA 安装文件 $cuda_file 不存在"
        sh "$cuda_file" --silent --toolkit || sh "$cuda_file" || error "CUDA 安装失败"
    else
        log "CUDA 已安装"
    fi
    nvcc -V || error "CUDA 安装验证失败"

    local svc="/lib/systemd/system/nvidia-persistenced.service"
    if [ ! -f "$svc" ]; then
        log "配置 NVIDIA 持久化服务..."
        cat > "$svc" <<EOF
[Unit]
Description=NVIDIA Persistence Daemon
Wants=syslog.target

[Service]
Type=forking
ExecStart=/usr/bin/nvidia-persistenced --user nvidia-persistenced
ExecStopPost=/bin/rm -rf /var/run/nvidia-persistenced

[Install]
WantedBy=multi-user.target
EOF
    fi
    if ! systemctl is-active nvidia-persistenced >/dev/null 2>&1; then
        systemctl enable nvidia-persistenced
        systemctl start nvidia-persistenced
    fi
    systemctl status nvidia-persistenced --no-pager || true

    if ! systemctl is-active nvidia-fabricmanager >/dev/null 2>&1; then
        log "安装 NVIDIA Fabric Manager..."
        if [ "$INSTALL_MODE" = "offline" ]; then
            fm_file=$(sed -n 's/^FABRIC_MANAGER=//p' <<< "$NVIDIA_OFFLINE_FOUND")
            log "使用离线 Fabric Manager 文件: $fm_file"
        else
            fm_file="$driver_dir/$NVIDIA_FM_NAME"
            log "下载 Fabric Manager..."
            wget -O "$fm_file" "$NVIDIA_FM_URL" || error "下载 Fabric Manager 失败"
        fi
        [ -f "$fm_file" ] || error "Fabric Manager 文件 $fm_file 不存在"
        apt-get install -y "$fm_file" || error "Fabric Manager 安装失败"
        systemctl start nvidia-fabricmanager || warn "fabricmanager 启动失败"
        systemctl enable nvidia-fabricmanager.service
    fi
    systemctl status nvidia-fabricmanager.service --no-pager || true

    if ! has nvidia-ctk; then
        log "安装 NVIDIA Container Toolkit..."
        if [ "$INSTALL_MODE" = "online" ]; then
            apt-get update || true
            pkg_install ca-certificates curl gnupg2
            curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
                | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg \
                || error "获取 NVIDIA 签名密钥失败"
            curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
                | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
                > /etc/apt/sources.list.d/nvidia-container-toolkit.list \
                || error "获取 NVIDIA 仓库列表失败"
            apt-get update || true
            apt-get install -y \
                "nvidia-container-toolkit=$NVIDIA_TOOLKIT_VERSION" \
                "nvidia-container-toolkit-base=$NVIDIA_TOOLKIT_VERSION" \
                "libnvidia-container-tools=$NVIDIA_TOOLKIT_VERSION" \
                "libnvidia-container1=$NVIDIA_TOOLKIT_VERSION" \
                || pkg_install nvidia-container-toolkit
        else
            log "使用离线容器工具包文件..."
            dpkg -i "$(sed -n 's/^LIBNVIDIA_CONTAINER=//p' <<< "$NVIDIA_OFFLINE_FOUND")" || warn "libnvidia-container1 安装失败"
            dpkg -i "$(sed -n 's/^LIBNVIDIA_CONTAINER_TOOLS=//p' <<< "$NVIDIA_OFFLINE_FOUND")" || warn "libnvidia-container-tools 安装失败"
            dpkg -i "$(sed -n 's/^CONTAINER_TOOLKIT_BASE=//p' <<< "$NVIDIA_OFFLINE_FOUND")" || warn "nvidia-container-toolkit-base 安装失败"
            dpkg -i "$(sed -n 's/^CONTAINER_TOOLKIT=//p' <<< "$NVIDIA_OFFLINE_FOUND")" || warn "nvidia-container-toolkit 安装失败"
        fi
    fi

    if has docker; then
        nvidia-ctk runtime configure --runtime=docker || warn "配置 docker runtime 失败"
        systemctl restart docker || warn "docker 重启失败"
    fi
    if has containerd; then
        nvidia-ctk runtime configure --runtime=containerd || warn "配置 containerd runtime 失败"
        systemctl restart containerd || warn "containerd 重启失败"
    fi
    nvidia-ctk --version || true
    log "所有步骤已完成！"
}

# =============================================================================
# 06  flow-control  流控 / QoS
#   mlnx  → Mellanox 网卡（Nvidia / Ascend 平台自动识别）
#   1823  → 1823 网卡（hinicadm3）
# =============================================================================
QOS_ERRORS=()

qos_warn() {
    warn "$1"
    QOS_ERRORS+=("$1")
}

qos_run() {
    local cmd="$1"
    if eval "$cmd" >/dev/null 2>&1; then
        log "$cmd 执行完成"
    else
        qos_warn "$cmd 执行失败"
    fi
}

detect_platform() {
    if has nvidia-smi; then
        echo "Nvidia"
    elif has npu-smi && npu-smi info >/dev/null 2>&1; then
        echo "Ascend"
    else
        echo "unknown"
    fi
}

# 输出 "ibdev:netdev" 列表（空格分隔）
qos_get_ibdev_netdev() {
    local out line ibdev netdev
    local -a mapping=()
    if ! out=$(ibdev2netdev 2>/dev/null); then
        qos_warn "ibdev2netdev 执行失败"
        return 0
    fi
    while IFS= read -r line; do
        [ -z "$line" ] && continue
        [[ "$line" != *"==>"* ]] && continue
        ibdev=$(awk '{print $1}' <<< "$line")
        netdev=$(awk -F'=>' '{print $2}' <<< "$line" | awk '{print $1}')
        mapping+=("$ibdev:$netdev")
    done <<< "$out"
    [ ${#mapping[@]} -eq 0 ] && qos_warn "未解析到任何 ibdev/netdev 映射"
    echo "${mapping[*]:-}"
}

qos_apply() {
    local mode="$1"
    shift
    local pair ibdev netdev
    for pair in "$@"; do
        [ -z "$pair" ] && continue
        ibdev="${pair%%:*}"
        netdev="${pair##*:}"
        log "-- 配置 $netdev ($ibdev)"
        if [ "$mode" = "nvidia" ]; then
            qos_run "mlnx_qos -i $netdev --pfc 0,0,0,0,1,0,0,0 --trust dscp"
            qos_run "mlnx_qos -i $netdev --prio_tc 0,0,0,0,1,0,0,0"
            qos_run "mlnx_qos -i $netdev --tsa ets,ets,ets,ets,ets,ets,ets,ets --tcbw 10,90,0,0,0,0,0,0"
        else
            qos_run "mlnx_qos -i $netdev --pfc 1,0,0,0,1,0,0,0 --trust dscp"
            qos_run "mlnx_qos -i $netdev --prio_tc 0,0,0,0,4,0,0,0"
            qos_run "mlnx_qos -i $netdev --tsa ets,ets,ets,ets,ets,ets,ets,ets --tcbw 10,0,0,0,90,0,0,0"
        fi
        qos_run "cma_roce_tos -d $ibdev -t 128"
    done
}

qos_ensure_rc_local() {
    local rc_local="/etc/rc.local"
    if [ ! -f "$rc_local" ]; then
        printf '#!/bin/bash\nexit 0\n' > "$rc_local"
        chmod 755 "$rc_local"
        log "创建 rc.local 并设置可执行权限"
    else
        chmod a+x "$rc_local" || qos_warn "无法修改 rc.local 可执行权限"
    fi
    qos_run "systemctl start rc-local"
    qos_run "systemctl enable rc-local"
}

qos_ensure_dispatch() {
    local dispatch="/etc/NetworkManager/dispatcher.d/pre-up.d/set-nvmeof-qos"
    local pair netdevs=()
    mkdir -p "$(dirname "$dispatch")"
    for pair in "$@"; do
        [ -z "$pair" ] && continue
        netdevs+=("${pair##*:}")
    done
    local content
    content="#!/bin/sh
netdevs_dscp=(${netdevs[*]:-})

netdev=\$1
action=\$2

[ \"x\$action\" != \"xpre-up\" ] && exit 0

for element in \"\${netdevs_dscp[@]}\"; do
    if [ \"\$element\" = \"\$netdev\" ]; then
        ibdev=\$(ibdev2netdev | grep -w \"\$netdev\" | awk '{print \$1}')
        mlnx_qos -i \"\$netdev\" --pfc 1,0,0,0,1,0,0,0 --trust=dscp
        cma_roce_tos -d \"\$ibdev\" -t 128
        mlnx_qos -i \"\$netdev\" --prio_tc 0,0,0,0,4,0,0,0
        mlnx_qos -i \"\$netdev\" --tsa ets,ets,ets,ets,ets,ets,ets,ets --tcbw 10,0,0,0,90,0,0,0
        exit 0
    fi
done
"
    if [ ! -f "$dispatch" ] || ! cmp -s <(printf '%s\n' "$content") "$dispatch"; then
        printf '%s\n' "$content" > "$dispatch"
        chmod 755 "$dispatch"
        log "dispatcher 脚本写入完成"
    fi
}

flow_control_mlnx() {
    local platform mapping_str
    platform=$(detect_platform)
    log "当前平台: $platform"
    case "$platform" in
        Nvidia|Ascend) ;;
        *) warn "未识别平台，跳过 QoS"; return 0 ;;
    esac

    mapping_str=$(qos_get_ibdev_netdev)
    local -a mapping=()
    if [ -n "$mapping_str" ]; then
        read -r -a mapping <<< "$mapping_str"
    fi
    echo "接口: ${mapping[*]:-}"

    if [ "$platform" = "Nvidia" ]; then
        qos_apply nvidia "${mapping[@]}"
    else
        qos_apply ascend "${mapping[@]}"
        qos_ensure_rc_local
        qos_ensure_dispatch "${mapping[@]}"
    fi

    if [ ${#QOS_ERRORS[@]} -ne 0 ]; then
        warn "执行过程中存在以下问题："
        local e
        for e in "${QOS_ERRORS[@]}"; do
            echo " - $e"
        done
        return 1
    fi
    echo "[OK] 全部执行成功，无错误"
    return 0
}

flow_control_1823() {
    has hinicadm3 || error "未找到 hinicadm3 命令，请确认驱动已正确安装"

    local -a ifaces=()
    read -r -a ifaces <<< "${IFACES_STR:-enp162s0f0 enp162s0f1}"

    local i
    for i in "${ifaces[@]}"; do
        log "开始配置接口: $i"
        hinicadm3 qos -i "$i" -t dcb -e 1 || error "$i DCB 启用失败"
        log "$i DCB 已启用"
        hinicadm3 qos -i "$i" -t pfc -e 1 -f 1,0,0,0,1,0,0,0 || error "$i PFC 配置失败"
        log "$i PFC 已配置"
        hinicadm3 qos -i "$i" --dev_trust dscp || error "$i dev trust 设置失败"
        log "$i dev trust 已设置为 dscp"
        hinicadm3 qos -i "$i" --port_trust dscp || error "$i port trust 设置失败"
        log "$i port trust 已设置为 dscp"
        hinicadm3 qos -i "$i" -t ets -c 0,1,2,3,4,5,6,7 -w 10,0,0,0,90,0,0,0 || error "$i ETS 配置失败"
        log "$i ETS 权重已配置"
        echo
    done
    log "所有接口 QoS 配置完成"
}

# =============================================================================
# 07  bandwidth  vdbench 带宽 / IO 测试
#   test  → 运行一次 vdbench 并实时解析统计行
#   table → 遍历 xfersize × threads 组合，生成 result.csv
# =============================================================================
VDBENCH_HOME="$SOURCE"
VDBENCH_CFG="fsd=fsd1,anchor=/mnt/72_74_fs/test,openflags=o_direct,depth=1,width=4096,files=1,size=8M
fwd=fwd1,fsd=fsd1,operation=write,fileio=sequential,fileselect=random,xfersize=64k,threads=128
rd=rd1,fwd=fwd1,elapsed=600,interval=1,depth=1,format=yes,fwdrate=max"
VDBENCH_WINDOW=15
VDBENCH_STABLE_ROUNDS=5
VDBENCH_THRESHOLD=0.25
VDBENCH_MAX_STABLE=3
VDBENCH_SIZES=("32k" "32k" "32k" "32k" "64k" "64k" "64k" "64k" "128k" "128k" "128k" "128k" "256k" "256k" "256k" "256k" "512k" "512k" "512k" "512k")
VDBENCH_THREADS=("32" "64" "128" "256" "32" "64" "128" "256" "32" "64" "128" "256" "32" "64" "128" "256" "32" "64" "128" "256")

write_vdbench_config() {
    local work_dir="$1"
    printf '%s\n' "$VDBENCH_CFG" > "$work_dir/config"
    echo "$work_dir/config"
}

# 运行 vdbench（$1 = 配置文件路径；其后为附加参数，缺省 "-f <配置>"）
run_vdbench() {
    local cfg="$1"
    shift
    [ $# -eq 0 ] && set -- "-f" "$cfg"
    local cp="$VDBENCH_HOME/vdbench.jar"
    [ -f "$cp" ] || cp="$(dirname "$cfg")/vdbench.jar"
    [ -f "$cp" ] || error "未找到 vdbench.jar（$VDBENCH_HOME/vdbench.jar）"
    local run_dir="$VDBENCH_HOME"
    [ -d "$run_dir" ] || run_dir="$(dirname "$cfg")"
    ( cd "$run_dir" && java -client -Xmx512m -Xms64m -cp "$cp" Vdb.Vdbmain "$@" )
}

# 解析 vdbench 统计行，输出 "延迟 带宽"；非统计行输出空
parse_vdb_line() {
    local line="$1"
    [[ "$line" =~ ^[0-9]{2}:[0-9]{2}:[0-9]{2} ]] || return 0
    local lat bw
    lat=$(awk '{print $4}' <<< "$line")
    bw=$(awk '{print $14}' <<< "$line")
    [[ "$lat" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 0
    [[ "$bw" =~ ^[0-9]+(\.[0-9]+)?$ ]] || return 0
    printf '%s %s\n' "$(printf '%.3f' "$lat")" "$(printf '%.1f' "$bw")"
}

bandwidth_test() {
    mount_nfs
    local work_dir cfg operation line lat_val bw_val _
    work_dir=$(mktemp -d /tmp/envpilot-vdbench-XXXXXX)
    cfg=$(write_vdbench_config "$work_dir")
    operation=$(awk -F',' '
        { for (i = 1; i <= NF; i++) if ($i ~ /operation=/) { split($i, a, "="); print toupper(a[2]); exit } }' "$cfg")

    log "开始运行 vdbench（配置：$cfg）"
    echo "=============================="
    run_vdbench "$cfg" 2>&1 | while read -r line; do
        [ -z "$(parse_vdb_line "$line")" ] && continue
        read -r lat_val bw_val _ <<< "$(parse_vdb_line "$line")"
        echo "$operation: Lat=$lat_val ms  BW=$bw_val MB/s"
    done
}

bandwidth_table() {
    mount_nfs
    local work_dir cfg result
    work_dir=$(mktemp -d /tmp/envpilot-vdbench-XXXXXX)
    cfg=$(write_vdbench_config "$work_dir")
    result="${ENVPILOT_RESULT_FILE:-./result.csv}"
    echo "xfersize,threads,latency_ms,bandwidth_MBps" > "$result"

    local i size thr operation line
    for i in "${!VDBENCH_SIZES[@]}"; do
        size="${VDBENCH_SIZES[$i]}"
        thr="${VDBENCH_THREADS[$i]}"
        echo "====================================="
        echo "开始测试: xfersize=$size threads=$thr"
        echo "====================================="

        sed -i "s/xfersize=[^,]*/xfersize=$size/" "$cfg"
        sed -i "s/threads=[^,]*/threads=$thr/" "$cfg"
        operation=$(grep -o 'operation=[^,]*' "$cfg" | head -1 | cut -d= -f2 | tr 'a-z' 'A-Z')

        local lat_array=() bw_array=() stable_lat=() stable_bw=()
        local stable_count=0 stable_results=0
        local lat_val bw_val _

        while read -r line; do
            [ -z "$(parse_vdb_line "$line")" ] && continue
            read -r lat_val bw_val _ <<< "$(parse_vdb_line "$line")"
            echo "$operation: Lat=$lat_val ms  BW=$bw_val MB/s"
            lat_array+=("$lat_val")
            bw_array+=("$bw_val")

            [ ${#bw_array[@]} -lt "$VDBENCH_WINDOW" ] && continue

            local recent=() v min max sum ratio avg
            recent=("${bw_array[@]: -$VDBENCH_WINDOW}")
            min="${recent[0]}"
            max="${recent[0]}"
            sum=0
            for v in "${recent[@]}"; do
                (( $(echo "$v < $min" | bc -l) )) && min=$v
                (( $(echo "$v > $max" | bc -l) )) && max=$v
                sum=$(echo "$sum + $v" | bc)
            done
            if (( $(echo "$sum == 0" | bc -l) )); then
                ratio=1
            else
                avg=$(echo "scale=6; $sum / $VDBENCH_WINDOW" | bc)
                ratio=$(echo "scale=6; ($max - $min) / $avg" | bc)
            fi

            if (( $(echo "$ratio < $VDBENCH_THRESHOLD" | bc -l) )); then
                stable_count=$((stable_count + 1))
            else
                stable_count=0
            fi

            if [ "$stable_count" -ge "$VDBENCH_STABLE_ROUNDS" ]; then
                echo ""
                echo "===== 检测到稳定窗口 ====="
                local sum_lat=0 sum_bw=0 j idx final_lat final_bw
                for j in $(seq 1 "$VDBENCH_WINDOW"); do
                    idx=$(( ${#lat_array[@]} - VDBENCH_WINDOW + j - 1 ))
                    sum_lat=$(echo "$sum_lat + ${lat_array[idx]}" | bc)
                    sum_bw=$(echo "$sum_bw + ${bw_array[idx]}" | bc)
                done
                final_lat=$(printf "%.3f" "$(echo "scale=6; $sum_lat / $VDBENCH_WINDOW" | bc)")
                final_bw=$(printf "%.1f" "$(echo "scale=6; $sum_bw / $VDBENCH_WINDOW" | bc)")
                echo "稳定平均 Latency(ms): $final_lat"
                echo "稳定平均 Bandwidth(MB/s): $final_bw"
                echo "=========================="
                stable_lat+=("$final_lat")
                stable_bw+=("$final_bw")
                stable_results=$((stable_results + 1))
                stable_count=0
                echo "已获得稳定结果 $stable_results / $VDBENCH_MAX_STABLE"
                echo ""
                lat_array=()
                bw_array=()
                [ "$stable_results" -ge "$VDBENCH_MAX_STABLE" ] && break
            fi
        done < <(run_vdbench "$cfg" 2>&1)

        if pkill -0 -f Vdbmain 2>/dev/null; then
            echo "上一轮 Vdbmain 还在，先杀掉"
            pkill -f Vdbmain || true
        fi

        local best_lat=0 max_bw=0 k bw
        if [ ${#stable_bw[@]} -gt 0 ]; then
            for k in "${!stable_bw[@]}"; do
                bw="${stable_bw[$k]}"
                if (( $(echo "$bw > $max_bw" | bc -l) )); then
                    max_bw=$bw
                    best_lat="${stable_lat[$k]}"
                fi
            done
            echo "===== 最终结果 ====="
            echo "Latency(ms): $best_lat"
            echo "Bandwidth(MB/s): $max_bw"
            echo "==================="
        else
            echo "未检测到稳定窗口"
        fi
        echo "$size,$thr,$best_lat,$max_bw" >> "$result"
        sleep 5
    done

    echo "====================================="
    echo "全部测试完成，结果保存在 $result"
    echo "====================================="
}

# =============================================================================
# 参数解析与分发
# =============================================================================
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

COMMAND="${1:-}"
[ -n "$COMMAND" ] && shift
case "$COMMAND" in
    -h|--help|help|"") usage; exit 0 ;;
esac

set_arg() {
    case "$1" in
        --arch) ARCH="$2" ;;
        --kind) KIND="$2" ;;
        --ip) CURRENT_IP="$2" ;;
        --hostname) HOSTNAME_VALUE="$2" ;;
        --agent) AGENT="$2" ;;
        --mode) INSTALL_MODE="$2" ;;
        --driver-dir) DRIVER_DIR="$2" ;;
        --ifaces) IFACES_STR="$2" ;;
    esac
}

while [ $# -gt 0 ]; do
    case "$1" in
        --arch|--kind|--ip|--hostname|--agent|--mode|--driver-dir|--ifaces)
            [ $# -ge 2 ] || error "参数 $1 缺少取值"
            set_arg "$1" "$2"
            shift 2
            ;;
        --arch=*|--kind=*|--ip=*|--hostname=*|--agent=*|--mode=*|--driver-dir=*|--ifaces=*)
            set_arg "${1%%=*}" "${1#*=}"
            shift
            ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            error "未知参数: $1（--help 查看用法）" ;;
    esac
done

echo "==================== EnvPilot 脚本执行开始 ===================="
echo "命令: $COMMAND"

case "$COMMAND" in
    network)
        TARGET_ARCH=$(detect_arch)
        log "目标架构: $TARGET_ARCH"
        cmd_network "$TARGET_ARCH"
        ;;
    mirror)
        TARGET_ARCH=$(detect_arch)
        log "目标架构: $TARGET_ARCH"
        cmd_mirror "$TARGET_ARCH"
        ;;
    docker)
        cmd_docker
        ;;
    k8s)
        TARGET_ARCH=$(detect_arch)
        log "目标架构: $TARGET_ARCH"
        cmd_k8s "$TARGET_ARCH"
        ;;
    driver-mlnx)
        cmd_driver_mlnx
        ;;
    driver-ascend)
        cmd_driver_ascend
        ;;
    driver-1823)
        cmd_driver_1823
        ;;
    driver-nvidia)
        cmd_driver_nvidia
        ;;
    flow-control)
        need_root
        case "${KIND:-mlnx}" in
            mlnx|MLNX) flow_control_mlnx ;;
            1823) flow_control_1823 ;;
            *) error "未知流控厂商：$KIND（仅支持 mlnx | 1823）" ;;
        esac
        ;;
    bandwidth)
        case "${KIND:-test}" in
            test|vdbench) bandwidth_test ;;
            table) bandwidth_table ;;
            *) error "未知带宽测试方式：$KIND（仅支持 test | table）" ;;
        esac
        ;;
    *)
        usage
        error "未知命令: $COMMAND"
        ;;
esac

echo "==================== EnvPilot 脚本执行结束 ===================="
