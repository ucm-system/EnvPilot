# scripts/ — 运维脚本目录

本目录存放 EnvPilot 真实运维执行所用的脚本，当前**只有一个文件**：

```
scripts/envpilot.sh
```

## envpilot.sh

单文件运维脚本，把原先分散的 `01_network` ~ `07_bandwidth_test` 七个模块全部内联，
含全部配置与逻辑，无外部依赖文件。

### 调用方式

```bash
bash envpilot.sh <command> [--arch x86|arm] [其他选项]
```

### 子命令

| 子命令 | 能力 | 对应任务类型 → 执行子类型 |
|:---|:---|:---|
| `network` | 网络配置（业务 IP + 路由） | 环境初始化 → 网络配置 |
| `mirror` | 镜像源配置 | 环境初始化 → 镜像源配置 |
| `docker` | Docker 离线安装 | 环境初始化 → Docker 安装 |
| `k8s` | K8S 节点初始化 | 环境初始化 → K8S 节点初始化 |
| `driver-mlnx` | Mellanox OFED 驱动 | 环境搭建 → Mellanox OFED 驱动安装 |
| `driver-ascend` | Ascend HDK 驱动 + 固件 | 环境搭建 → Ascend HDK 驱动安装 |
| `driver-1823` | 1823 网卡驱动 + 固件 | 环境搭建 → 1823 网卡驱动安装 |
| `driver-nvidia` | NVIDIA 驱动 + CUDA + Toolkit | 环境搭建 → NVIDIA 驱动环境安装 |
| `flow-control` | 流控 / QoS 配置 | 环境搭建 → 流控 / QoS 配置 |
| `bandwidth` | vdbench 带宽测试 | （脚本直接调用） |

### 通用选项

| 选项 | 说明 | 环境变量 |
|:---|:---|:---|
| `--arch <x86\|arm\|auto>` | 目标机架构，默认 `auto`（按 `uname -m` 判断） | `ARCH` |
| `--kind <v>` | 流控厂商 `mlnx\|1823`；带宽测试 `test\|table` | `KIND` |
| `--ip <x.x.x.x>` | 管理 IP | `CURRENT_IP` |
| `--hostname <name>` | 主机名 | `HOSTNAME_VALUE` |
| `--agent <internal\|huaweicloud>` | 镜像源 | `AGENT` |
| `--mode <online\|offline>` | NVIDIA 安装模式 | `INSTALL_MODE` |
| `--driver-dir <目录>` | 离线安装包目录 | `DRIVER_DIR` |
| `--ifaces "a b"` | 1823 网卡 QoS 接口列表 | `IFACES` |
| `-h, --help` | 显示帮助 | — |

### 约定

- **退出码**：`0` 表示成功，非 `0` 表示失败（平台据此判定任务成功/失败）
- **stdout**：即任务日志，平台逐行写入任务详情页
- **root 权限**：写 `/etc`、操作 systemd 单元需要 root，平台执行时按需 `sudo`

## 平台侧对接

| 位置 | 作用 |
|:---|:---|
| `app/task_kinds.py` | 子类型注册表：子类型 → 脚本子命令、兼容架构、参数声明 |
| `app/remote_exec.py` | SSH 执行引擎：SFTP 推送脚本到目标机 `/tmp` → 执行 → 实时回传日志 → 清理 |
| `app/executor.py` → `_run_script_kind()` | 任务执行入口：解析目标机 → 逐台执行 → 汇总结果 |

## ⚠️ 新节点上线前必做

网络配置依赖脚本内联的网卡规划表，需先补充该节点的规划行：

| 架构 | 变量名 | 位置 |
|:---|:---|:---|
| x86 | `NETPLAN_TABLE` | 按管理 IP **末段**匹配（如 `141.111.32.56` → `56`） |
| ARM | `ARM_IFCFG_TABLE` | 按**完整管理 IP**匹配 |

格式示例：

```
# x86：末段|DNS模式(0/1)|接口规划(; 分隔，"接口 地址[/前缀] [MTU]")
56|0|enp25s0f0np0 192.168.1.21/24;enp25s0f1np1 192.168.90.101/24 5500;ens10f0 141.111.32.56/21

# ARM：管理IP|"接口 地址[/前缀]" 逗号分隔
141.111.32.64|enp67s0f0np0 192.168.3.43/24,enp67s0f1np1 192.168.4.43/24,enp189s0f2 100.102.249.42/24
```

未补充时，网络配置任务会报「未找到匹配的网卡规划」。

## 依赖的外部资源

脚本运行时会挂载 NFS 获取安装包：

| 项 | 值 |
|:---|:---|
| NFS 服务 | `192.168.3.6:/private` |
| 挂载点 | `/mnt/private` |
| 安装包目录 | `/mnt/private/ci/package/env_precheck` |

可用 `ENVPILOT_SKIP_NFS=1` 跳过挂载（需自行准备安装包）。
