# Ascend 环境搭建指南（全流程）

> 适用对象：新入职同事、首次接触昇腾 NPU 服务器的运维/研发同学。
>
> 本文覆盖一台昇腾服务器**从裸机到可跑训练/推理任务**的完整流程，并说明每一步在 **EnvPilot 平台**中如何通过「任务管理」自动化完成。
> 标注 🤖 的环节可以在 EnvPilot 中一键执行；标注 🖐️ 的环节必须人工在 BMC / 物理机上操作。

---

## 目录

1. [整体流程总览](#1-整体流程总览)
2. [阶段一：操作系统安装（人工）🖐️](#2-阶段一操作系统安装人工)
3. [阶段二：BIOS 与 CPU 性能配置（人工）🖐️](#3-阶段二bios-与-cpu-性能配置人工)
4. [阶段三：管理网口配置（人工）🖐️](#4-阶段三管理网口配置人工)
5. [阶段四：机器登记与纳管（EnvPilot）🤖](#5-阶段四机器登记与纳管envpilot)
6. [阶段五：环境初始化（EnvPilot 任务）🤖](#6-阶段五环境初始化envpilot-任务)
7. [阶段六：驱动安装（EnvPilot 任务）🤖](#7-阶段六驱动安装envpilot-任务)
8. [阶段七：流控 / QoS 配置（EnvPilot 任务）🤖](#8-阶段七流控--qos-配置envpilot-任务)
9. [阶段八：环境验证与配置登记 🤖](#9-阶段八环境验证与配置登记-)
10. [阶段九：CANN 与 torch-npu 安装（人工登录操作）](#10-阶段九cann-与-torch-npu-安装人工登录操作)
11. [阶段十：持续巡检与故障处理 🤖](#11-阶段十持续巡检与故障处理-)
12. [附录 A：任务执行顺序速查表](#附录-a任务执行顺序速查表)
13. [附录 B：常见问题](#附录-b常见问题)

---

## 1. 整体流程总览

一台昇腾服务器从开箱到可用，共 **10 个阶段**：

| 阶段 | 内容 | 执行方式 | 是否必需 |
|:---:|:---|:---|:---:|
| 一 | 操作系统安装（openEuler 22.03 LTS SP4 aarch64） | 🖐️ 人工（BMC 挂载 ISO） | ✅ 必须 |
| 二 | BIOS / CPU 超频配置 | 🖐️ 人工（重启进 BIOS） | ⚠️ 视需求 |
| 三 | 管理网口 IP 配置 | 🖐️ 人工（本地控制台） | ✅ 必须 |
| 四 | 机器登记到 EnvPilot | 🤖 平台录入 | ✅ 必须 |
| 五 | 环境初始化（网络 / 镜像源 / Docker / K8S） | 🤖 EnvPilot 任务 | ✅ 必须 |
| 六 | 驱动安装（Mellanox OFED / Ascend HDK / 1823） | 🤖 EnvPilot 任务 | ✅ 必须 |
| 七 | 流控 / QoS 配置 | 🤖 EnvPilot 任务 | ⚠️ 多机组网必需 |
| 八 | 环境验证与配置登记 | 🤖 EnvPilot 任务 | ✅ 必须 |
| 九 | CANN + torch-npu 安装 | 🖐️ 人工 SSH 操作 | ✅ 必须 |
| 十 | 持续巡检与故障处理 | 🤖 EnvPilot 任务 | 持续 |

**核心原则**：**阶段一到三是「人把机器弄上线」，阶段四以后是「平台把机器配置成可用状态」。**
前三阶段无法自动化（机器还没联网），后七阶段除 CANN 安装外都可以在 EnvPilot 里点几下完成。

---

## 2. 阶段一：操作系统安装（人工）🖐️

### 2.1 镜像要求

| 项 | 要求 |
|:---|:---|
| 系统 | **openEuler 22.03 LTS SP4**（everything，aarch64） |
| 镜像名 | `openEuler-22.03-LTS-SP4-everything-aarch64-dvd` |
| 下载地址 | <https://mirrors.huaweicloud.com/openeuler/openEuler-22.03-LTS-SP4/ISO/aarch64/> |

> ⚠️ **必须是 everything 版**，否则 K8S 阶段会缺包；`aarch64` 对应鲲鹏/昇腾 ARM 架构。

### 2.2 安装步骤

**Step 1：BMC 挂载镜像**
1. 浏览器登录服务器 BMC 管理界面
2. 打开「虚拟光驱 / Virtual Media」，导入上一步下载的 ISO
3. 将启动设备设为光驱，强制重启服务器

**Step 2：进入安装流程**
- 选择 `Install openEuler` → 选择语言（建议 English，避免中文路径问题）

**Step 3：磁盘与存储配置**
- 选择安装位置
- 建议选择「自定义存储配置」→ 删除现有分区 → 选择「自动创建」，得到干净分区
- 若追求性能，可将 `/data` 单独挂载到大容量盘（Docker 数据目录默认 `/data/docker`）

**Step 4：设置 root 密码并完成安装**
- 配置 root 账户密码（**请记录下来，EnvPilot 需要用它做 SSH 自动化**）
- 开始安装，完成后重启

### 2.3 安装后验证

```bash
uname -a          # 应显示 aarch64
cat /etc/os-release   # 应显示 openEuler 22.03
```

### 2.4 开启 SSH 服务（关键，后续全靠它）

```bash
systemctl enable --now sshd
systemctl status sshd
```

> EnvPilot 的所有自动化都基于 SSH。**如果 sshd 没起来，后面所有任务都会失败。**

---

## 3. 阶段二：BIOS 与 CPU 性能配置（人工）🖐️

> 可选环节。需要极致推理性能时开启，普通开发机可跳过。

**步骤**
1. 重启服务器，在启动画面按提示键（多为 `DEL` / `F11`）进入 BIOS
2. 找到 `CPU 超频 / Performance / Power Management` 相关设置
3. 启用超频或性能模式，保存并退出（`F10`）

**注意事项**
- 超频会显著增加功耗与发热，确认机房散热能力
- 超频后建议观察 `npu-smi info` 与系统温度，确认无降频告警
- 具体型号的 BIOS 选项参考内部文档：<https://3ms.huawei.com/km/blogs/details/15154261>

---

## 4. 阶段三：管理网口配置（人工）🖐️

这一步是为了让机器**能通过网络被访问到**，是后续所有自动化的前提。

**步骤**
1. 在 BMC 的「远程控制台」中登录服务器系统
2. 查看当前网卡：`ip a`，确认管理网口名称（通常是板载的 `enp*` 或者 BMC 独立网口）
3. 配置静态 IP（与运维确认规划）：

```bash
# 示例：openEuler 使用 nmcli
nmcli con mod <连接名> ipv4.addresses 141.111.32.72/21
nmcli con mod <连接名> ipv4.gateway 141.111.32.1
nmcli con mod <连接名> ipv4.dns "7.192.71.241 7.192.71.4"
nmcli con mod <连接名> ipv4.method manual
nmcli con up <连接名>
```

4. 验证：`ping <网关>`，从其他机器 `ssh root@<IP>`

> 📌 **把这个管理 IP 记下来**，阶段四要用它登记到 EnvPilot。
>
> 📌 业务网卡（多网口、大网）**不用手工配**，阶段五的「网络配置」任务会自动完成。

---

## 5. 阶段四：机器登记与纳管（EnvPilot）🤖

从现在开始进入 EnvPilot 平台操作。

### 5.1 登记机器

**路径**：EnvPilot →「机器列表」→「新增机器」

| 字段 | 填写说明 |
|:---|:---|
| 主机名称 | 如 `npu-node-01`（**全局唯一**） |
| IP | 阶段三配置的管理 IP |
| 架构 | **ARM64** |
| 环境类型 | **Ascend** |
| CPU / 内存 | 可留空，后续「机器信息采集」任务会自动回填 |
| SSH 端口 | 默认 22 |
| SSH 用户名 | `root` |
| SSH 密码 | root 密码（阶段一设置的） |

> ⚠️ **SSH 用户名与密码必填**。不填的话，所有自动化任务都会跳过这台机器。
>
> ⚠️ 当前版本 SSH 密码是**明文存储**在数据库中，请确保数据库文件访问受控。

### 5.2 验证 SSH 连通性

在机器详情页点击「测试连接」，确认返回成功。

### 5.3 加入资源池（推荐）

**路径**：「资源池」→ 新建池（如 `Ascend 训练池`）→「加入机器」

> 加入资源池后，可以**对整个池批量下发任务**，不用一台台点。

### 5.4 采集机器信息

**路径**：「任务管理」→「新建任务」→ 类型选「机器信息采集」→ 目标选机器 → 创建 →「触发执行」

执行完成后，机器详情页的 OS / CPU / 内存 / 硬件信息会被**真实采集结果**自动回填。

---

## 6. 阶段五：环境初始化（EnvPilot 任务）🤖

> **必须严格按 1→2→3→4 的顺序执行**，后一步依赖前一步。
> 全部在「任务管理 → 新建任务 → 任务类型选「环境初始化」→ 选择对应子类型」中创建。

### 6.1 顺序总览

```
① 网络配置 → ② 镜像源配置 → ③ Docker 安装 → ④ K8S 节点初始化
```

| 步骤 | 子类型 | 作用 | 备注 |
|:---:|:---|:---|:---|
| ① | 网络配置 | 配置业务网卡 IP、大网路由 | 依赖阶段三的管理 IP 匹配 |
| ② | 镜像源配置 | 切换为内网/华为云源 | 后续装包依赖它 |
| ③ | Docker 安装 | 离线装 Docker + 开机自启 | 幂等，已装会跳过 |
| ④ | K8S 节点初始化 | containerd + kubelet + 昇腾 runtime | 需 ①②③ 完成 |

### 6.2 ① 网络配置

**新建任务** → 任务类型「环境初始化」→ 执行子类型「**网络配置**」

**它做了什么**：
- 读取机器的管理 IP，取最后一段数字，匹配脚本内联的 `ARM_IFCFG_TABLE` 规划表
- 逐网卡写 `/etc/sysconfig/network-scripts/ifcfg-*`
- 特殊接口 `enp189*` 配置管理网 IP、默认路由 `100.102.249.1`、3 个 DNS
- 大网路由 `141.0.0.0/8 via 141.111.32.1` 写入 `route-enp189s0f0`
- 执行 `ifdown` / `ifup` 使配置生效

**执行前确认**：
- 平台上的机器 IP 与真实管理 IP **完全一致**（脚本靠它匹配规划表）
- 该管理 IP **已存在于脚本的 `ARM_IFCFG_TABLE` 中**（见下方说明）

**⚠️ 高风险提示**：这个任务会重启网卡。如果配置错误，**可能导致 SSH 断开、机器失联**。
建议在 BMC 控制台保持一个会话开着，以便失联时救援。

**⚠️ 新节点必读：网卡规划表**

单文件脚本 `scripts/envpilot.sh` 把网卡 IP 规划**内联为变量 `ARM_IFCFG_TABLE`**，
不再依赖外部配置文件。格式为每行一个节点：

```
管理IP | 接口 地址[/前缀],接口 地址[/前缀],...
```

示例（截取自脚本）：

```
"141.111.32.64|enp67s0f0np0 192.168.3.43/24,enp67s0f0np0 192.168.10.43/24,enp67s0f1np1 192.168.4.43/24,enp189s0f2 100.102.249.42/24"
"141.111.32.68|enp67s0f0np0 192.168.3.11/24,enp67s0f0np0 192.168.10.11/24,enp67s0f1np1 192.168.4.11/24,enp189s0f1 100.102.249.43/24"
```

**新机器上线前**：在 `ARM_IFCFG_TABLE` 中追加该节点的一行，
「管理 IP」必须与平台台账登记的 IP 完全一致，否则任务会报错「未找到该 IP 的网卡规划」。

### 6.3 ② 镜像源配置

**执行子类型**：「**镜像源配置**」

**它做了什么**：
- ARM 架构写 `/etc/yum.repos.d/openEuler.repo`（everything / EPOL / update 三个仓库）
- 镜像源由任务创建时的「镜像源」参数决定，直接传给脚本 `--agent`
  - `internal` → 内网 `mirrors.tools.huawei.com`
  - `huaweicloud` → 华为云 `mirrors.huaweicloud.com`
- 执行 `yum clean all && yum makecache`

**如何切换源**：新建任务时在执行参数里选择「镜像源」，**无需修改任何文件**。

**验证**：任务日志中 `yum makecache` 无报错即成功。

### 6.4 ③ Docker 安装

**执行子类型**：「**Docker 安装**」

**它做了什么**：
1. 检测是否已装 → 已装则直接跳过（幂等）
2. 从 NFS 共享目录取 `docker-24.0.9-arm.tgz`
3. 解压二进制 → 拷到 `/usr/bin/`
4. 创建 `/etc/systemd/system/docker.service`（数据目录 `/data/docker`）
5. `systemctl enable --now docker`
6. 把当前用户加入 docker 组

**执行后验证**：
```bash
docker --version
docker info | grep "Docker Root Dir"   # 应为 /data/docker
systemctl is-active docker             # 应为 active
```

> 💡 若提示找不到安装包，检查 NFS `/mnt/private/ci/package/env_precheck/` 下是否放了 tgz。

### 6.5 ④ K8S 节点初始化

**执行子类型**：「**K8S 节点初始化**」

**它做了什么**：
1. 关闭 firewalld、清 iptables、关 SELinux、关 swap
2. 设置主机名（取任务参数「节点主机名」，留空则保持目标机当前主机名）
3. 加载 `overlay` / `br_netfilter` 内核模块
4. sysctl 调优（inotify 上限、somaxconn 等）+ **hugepages 16384**
5. 配置 chrony 时间同步（东八区）
6. 安装 runc、containerd（SystemdCgroup + 阿里 pause 镜像）
7. **配置昇腾 docker runtime**（Ascend-docker-runtime）
8. 安装 kubelet / kubeadm / kubectl + crictl / nerdctl
9. 加载 K8S 镜像

**执行前确认**：
- 如需自定义主机名，在任务参数「节点主机名」中填写
- NFS 目录下有 containerd / runc / kube 组件 / 昇腾 runtime 安装包

**执行后加入集群**：
```bash
# 1. 登录主节点，生成 join 命令
kubeadm token create --print-join-command

# 2. 在本节点执行，末尾追加 cri-socket 参数
kubeadm join <主节点IP>:6443 --token <token> --discovery-token-ca-cert-hash <hash> \
  --cri-socket unix:///run/containerd/containerd.sock

# 3. 回主节点确认节点已加入
kubectl get nodes
```

---

## 7. 阶段六：驱动安装（EnvPilot 任务）🤖

**任务类型选「环境搭建」**，按机器实际网卡情况选择子类型。

### 7.1 顺序建议

```
Mellanox OFED 驱动 → Ascend HDK 驱动 → （如需）1823 网卡驱动
```

> 网卡驱动（Mellanox / 1823）与 NPU 驱动（Ascend HDK）互相独立，但都必须在**流控配置之前**完成。

### 7.2 Mellanox OFED 驱动安装

**执行子类型**：「**Mellanox OFED 驱动安装**」

**它做了什么**：
- 解压 `IB_NIC-CX4_CX4Lx_CX5_CX6-openEuler22.03-mlx5_core-5.8-1.1.2-aarch64.tgz`
- 安装编译依赖（gcc、dkms、kernel-devel 等）
- 执行 `mlnxofedinstall --with-nfsrdma --without-fw-update --force --add-kernel-support`
- `dracut -f` 更新 initramfs
- 重启 `openibd` 服务

**验证**：
```bash
ofed_info -s        # 显示 OFED 版本
ibdev2netdev        # 端口映射，状态应为 Link Up
```

> 💡 安装完成后**建议重启**服务器。

### 7.3 Ascend HDK 驱动安装

**执行子类型**：「**Ascend HDK 驱动安装**」
（仅环境类型为 Ascend 的机器可选）

**它做了什么**：
1. 幂等检测：若 `npu-smi` 已可用则跳过
2. 检查驱动与固件包是否存在
3. 安装依赖 `make dkms gcc kernel-headers kernel-devel`
4. 创建 `HwHiAiUser` 用户与用户组
5. 驱动安装：`Ascend-hdk-910b-npu-driver_25.2.3.run --full --install-for-all`
6. 固件安装：`Ascend-hdk-910b-npu-firmware_7.7.0.10.220.run --full`
7. `npu-smi info` 验证

**验证**：
```bash
npu-smi info
```

应看到 NPU 卡列表、温度、功耗、显存占用等信息。

### 7.4 1823 网卡驱动安装（按需）

**执行子类型**：「**1823 网卡驱动安装**」

**它做了什么**：
- 安装 `rdma-core` 相关组件
- 解压驱动包，执行 `./install.sh roce`
- 解压固件包，执行 `./install.sh`
- `hinicadm3 version -i hinic0` 校验固件版本

> 💡 安装完成后**建议重启**服务器使固件生效。

---

## 8. 阶段七：流控 / QoS 配置（EnvPilot 任务）🤖

> 单机可不配；**多机 RDMA 组网（训练集群）必须配置**，否则会出现丢包、带宽不达标。

**执行子类型**：「**流控 / QoS 配置**」，创建时选择网卡厂商：

| 厂商 | 适用 | 说明 |
|:---|:---|:---|
| Mellanox（MLNX） | CX 系列网卡 | 自动识别平台，Ascend 平台会额外配置开机自启 |
| 1823 | 1823 网卡 | 仅适用特定 1823 环境 |

### 8.1 Mellanox 流控做了什么

1. 自动识别平台（`npu-smi` 存在即判为 Ascend）
2. `ibdev2netdev` 获取 IB 设备与网卡的映射
3. 按平台下发 QoS 参数：

| 参数 | Ascend 平台取值 |
|:---|:---|
| PFC | `1,0,0,0,1,0,0,0`（优先级 0 和 4 开启） |
| prio_tc | `0,0,0,0,4,0,0,0` |
| ETS 权重 | `10,0,0,0,90,0,0,0` |
| trust | `dscp` |
| RoCE ToS | `128` |

4. Ascend 平台额外创建 `/etc/rc.local` 与 NetworkManager dispatcher 脚本，实现**网卡重启后 QoS 自动恢复**

### 8.2 验证

```bash
# 查看 PFC 状态
mlnx_qos -i <网卡名>

# 应看到 priority 0 和 4 的 PFC 为 enabled
# 以及 trust state: dscp
```

---

## 9. 阶段八：环境验证与配置登记 🤖

### 9.1 执行健康巡检

**路径**：「健康检查」→ 选择机器 →「巡检」（或「一键巡检」全部机器）

巡检会真实 SSH 采集并判定 **7 项指标**：

| 检查项 | 判定标准 |
|:---|:---|
| SSH 连通性 | 端口可达 + 登录成功 |
| 内存使用率 | < 90% |
| 磁盘使用率 | `/` 与 `/data` 均 < 90% |
| NPU 状态 | `npu-smi info` 正常返回 |
| NPU 驱动版本 | 可读取版本号 |
| 网卡驱动 | `ethtool -i` 可读取 |
| Docker 状态 | 已安装 + 运行中 + 开机自启 |

结果分为「正常 / 异常」，异常会给出具体原因。

### 9.2 登记环境配置

**路径**：「环境配置」→「新增配置」

| 字段 | 填写示例 |
|:---|:---|
| 配置名称 | `Ascend 910B 标准训练环境` |
| CANN 版本 | `8.0.RC2` |
| Driver 版本 | `25.2.3` |
| Python 版本 | `3.10` |
| PyTorch 版本 | `2.3.0` |
| 环境变量 | `source /usr/local/Ascend/ascend-toolkit/set_env.sh` |
| 绑定对象 | 绑定到机器或整个资源池 |

> 这是团队的「环境字典」，方便新人查询某台机器到底装的什么版本，避免版本错配。

---

## 10. 阶段九：CANN 与 torch-npu 安装（人工登录操作）

> ⚠️ **这一步目前没有自动化脚本**，需要登录机器手工操作。

### 10.1 安装 CANN Toolkit

```bash
chmod +x Ascend-cann-toolkit_8.0.RC2_linux-aarch64.run
./Ascend-cann-toolkit_8.0.RC2_linux-aarch64.run --install

# 加载环境变量
source /usr/local/Ascend/ascend-toolkit/set_env.sh
```

建议把 `source` 命令写入 `~/.bashrc`，避免每次手动加载。

### 10.2 安装 PyTorch + torch-npu

```bash
pip install torch==2.3.0
pip install torch-npu==2.3.0.post1
```

> ⚠️ **版本必须严格匹配**：torch-npu 版本与 torch 版本有官方配套表，装错版本会导致 import 失败或计算结果异常。

### 10.3 验证

```python
import torch
import torch_npu

print(torch_npu.npu.is_available())     # True
print(torch_npu.npu.device_count())     # NPU 卡数，如 8
x = torch.randn(2, 3).npu()
print((x @ x.T).shape)                  # torch.Size([2, 2])
```

三项全部符合预期，才算环境搭建完成。

---

## 11. 阶段十：持续巡检与故障处理 🤖

### 11.1 日常巡检

- **手动**：「健康检查」→「一键巡检」，一次巡检所有机器
- 也可在「环境总览」页看异常机器清单，点击「重新巡检」

### 11.2 故障处理流程

```
环境总览发现异常机器
        ↓
点击「故障修复」→ 创建「故障修复」任务（子类型：通用故障排查与修复）
        ↓
任务自动执行：磁盘/内存/Docker/containerd/NPU/网卡驱动/时间同步 逐项检查
        ↓
自动尝试恢复：重启停摆的 Docker / containerd 服务
        ↓
查看日志结论 → 再点「重新巡检」确认是否恢复
```

### 11.3 查看历史

- 「任务管理」可按类型、子类型、状态筛选历史任务
- 任务详情页保留完整执行日志，包含每台机器的脚本输出
- 「巡检记录」保留历史巡检结果与异常原因

---

## 附录 A：任务执行顺序速查表

新机上线，按这个表从上到下依次点：

| 序号 | 任务类型 | 执行子类型 | 前置条件 | 预计耗时 |
|:---:|:---|:---|:---|:---:|
| 1 | 机器信息采集 | — | SSH 凭据已配 | 10 秒 |
| 2 | 环境初始化 | 网络配置 | 管理 IP 已在台账 | 1 分钟 |
| 3 | 环境初始化 | 镜像源配置 | 网络已通 | 1~2 分钟 |
| 4 | 环境初始化 | Docker 安装 | NFS 已挂载 | 1~2 分钟 |
| 5 | 环境初始化 | K8S 节点初始化 | 上面 2~4 完成 | 5~10 分钟 |
| 6 | 环境搭建 | Mellanox OFED 驱动安装 | NFS 有驱动包 | 10~20 分钟 |
| 7 | 环境搭建 | Ascend HDK 驱动安装 | NFS 有驱动包 | 10~15 分钟 |
| 8 | 环境搭建 | 1823 网卡驱动安装（按需） | NFS 有包 | 5~10 分钟 |
| 9 | 环境搭建 | 流控 / QoS 配置 | 网卡驱动已装 | 1 分钟 |
| 10 | 健康检查 | — | 全部完成 | 1 分钟/台 |
| 11 | — | CANN + torch-npu（人工） | — | 15~30 分钟 |

> 💡 **整池批量执行**：把机器都加进同一个资源池，任务目标选「整个资源池」，一次下发全部机器。

---

## 附录 B：常见问题

**Q1：任务一直显示「执行中」不动？**
先看任务日志是否停在「上传脚本」。可能是 SSH 不通或密码错误。
若平台重启过，卡住的任务不会自动恢复（后台线程随进程结束），需要点「重新执行」。

**Q2：日志提示「跳过 xxx：未配置 SSH 用户名/密码」？**
去机器编辑页补上 SSH 账号密码再重跑。

**Q3：网络配置任务执行后机器失联了？**
大概率是网卡配置文件与机器实际网卡名不匹配。通过 BMC 控制台进入系统，
检查 `/etc/sysconfig/network-scripts/` 下的 `ifcfg-*` 是否与 `ip a` 看到的网卡名一致，修正后 `ifup` 恢复。

**Q4：K8S 初始化失败，提示找不到安装包？**
检查 NFS 挂载是否成功：`mountpoint -q /mnt/private && echo OK`。
再确认 `/mnt/private/ci/package/env_precheck/` 下文件齐全。

**Q5：驱动装完 `npu-smi` 仍不可用？**
昇腾驱动安装后通常需要**重启**，或至少重新加载内核模块。先 `reboot` 再验证。

**Q6：流控配置后带宽还是不达标？**
逐项排查：① 网卡驱动是否装对版本 ② `ibdev2netdev` 是否 Link Up ③ PFC 是否在优先级 0/4 开启
④ 交换机侧 PFC 是否同为 DSCP trust 模式。流控必须**两端一致**才有效。

**Q7：CANN 安装报「版本不匹配」？**
检查 `torch-npu` 与 `torch` 版本配套关系，以及 CANN 版本是否与驱动固件版本匹配（参考昇腾官方配套表）。
