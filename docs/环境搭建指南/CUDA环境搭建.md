# CUDA 环境搭建指南（全流程）

> 适用对象：新入职同事、首次接触 NVIDIA GPU 服务器的运维/研发同学。
>
> 本文覆盖一台 NVIDIA GPU 服务器**从裸机到可跑训练/推理任务**的完整流程，并说明每一步在 **EnvPilot 平台**中如何通过「任务管理」自动化完成。
> 标注 🤖 的环节可以在 EnvPilot 中一键执行；标注 🖐️ 的环节必须人工在 BMC / 物理机上操作。

---

## 目录

1. [整体流程总览](#1-整体流程总览)
2. [阶段一：操作系统安装（人工）🖐️](#2-阶段一操作系统安装人工)
3. [阶段二：BIOS 与 CPU 性能配置（人工）🖐️](#3-阶段二bios-与-cpu-性能配置人工)
4. [阶段三：管理网口配置（人工）🖐️](#4-阶段三管理网口配置人工)
5. [阶段四：机器登记与纳管（EnvPilot）🤖](#5-阶段四机器登记与纳管envpilot)
6. [阶段五：环境初始化（EnvPilot 任务）🤖](#6-阶段五环境初始化envpilot-任务)
7. [阶段六：NVIDIA 驱动环境安装（EnvPilot 任务）🤖](#7-阶段六nvidia-驱动环境安装envpilot-任务)
8. [阶段七：网卡驱动与流控配置 🤖](#8-阶段七网卡驱动与流控配置-)
9. [阶段八：环境验证与配置登记 🤖](#9-阶段八环境验证与配置登记-)
10. [阶段九：PyTorch 安装与验证（人工登录操作）](#10-阶段九pytorch-安装与验证人工登录操作)
11. [阶段十：持续巡检与故障处理 🤖](#11-阶段十持续巡检与故障处理-)
12. [附录 A：任务执行顺序速查表](#附录-a任务执行顺序速查表)
13. [附录 B：常见问题](#附录-b常见问题)

---

## 1. 整体流程总览

一台 CUDA 服务器从开箱到可用，共 **10 个阶段**：

| 阶段 | 内容 | 执行方式 | 是否必需 |
|:---:|:---|:---|:---:|
| 一 | 操作系统安装（Ubuntu 22.04 LTS x86_64） | 🖐️ 人工（BMC 挂载 ISO） | ✅ 必须 |
| 二 | BIOS / CPU 超频配置 | 🖐️ 人工（重启进 BIOS） | ⚠️ 视需求 |
| 三 | 管理网口 IP 配置 | 🖐️ 人工（本地控制台） | ✅ 必须 |
| 四 | 机器登记到 EnvPilot | 🤖 平台录入 | ✅ 必须 |
| 五 | 环境初始化（网络 / 镜像源 / Docker / K8S） | 🤖 EnvPilot 任务 | ✅ 必须 |
| 六 | NVIDIA 驱动环境安装 | 🤖 EnvPilot 任务 | ✅ 必须 |
| 七 | 网卡驱动（Mellanox）与流控配置 | 🤖 EnvPilot 任务 | ✅ 必须（多机） |
| 八 | 环境验证与配置登记 | 🤖 EnvPilot 任务 | ✅ 必须 |
| 九 | PyTorch 安装与验证 | 🖐️ 人工 SSH 操作 | ✅ 必须 |
| 十 | 持续巡检与故障处理 | 🤖 EnvPilot 任务 | 持续 |

**与 Ascend 流程的主要差异**：

| 对比项 | CUDA（x86_64） | Ascend（ARM64） |
|:---|:---|:---|
| 操作系统 | Ubuntu 22.04（jammy） | openEuler 22.03 LTS SP4 |
| 包管理 | apt | yum |
| 网络配置方式 | netplan | sysconfig |
| 加速器驱动 | NVIDIA 驱动 + CUDA Toolkit | Ascend HDK 驱动 + 固件 |
| 容器 runtime | nvidia-container-toolkit | Ascend-docker-runtime |
| 深度学习栈 | torch + CUDA | torch + torch-npu + CANN |

---

## 2. 阶段一：操作系统安装（人工）🖐️

### 2.1 镜像要求

| 项 | 要求 |
|:---|:---|
| 系统 | **Ubuntu 22.04 LTS**（jammy，x86_64） |
| 版本 | Server 版（不需要图形界面） |
| 下载地址 | <https://releases.ubuntu.com/22.04/> 或内网镜像 |

> ⚠️ **必须是 22.04（jammy）**。镜像源配置脚本内置的是 jammy 源，换版本会导致 apt 失效。
> ⚠️ UltraISO / Rufus 制作启动盘时选 **UEFI** 模式。

### 2.2 安装步骤

**Step 1：BMC 挂载镜像**
1. 浏览器登录服务器 BMC 管理界面
2. 「虚拟光驱 / Virtual Media」导入 Ubuntu ISO
3. 启动设备设为光驱，强制重启

**Step 2：进入安装流程**
- 选择 `Install Ubuntu Server`
- 语言选择 English（避免中文路径问题）
- 键盘布局默认即可

**Step 3：网络配置（安装器阶段）**
- 安装器会自动发现网卡（DHCP），**这里先保持默认或手填管理 IP**
- 后续阶段三会再规范配置

**Step 4：磁盘与存储配置**
- 选择 `Use an entire disk`
- 建议单独规划 `/data` 分区（Docker 数据目录默认 `/data/docker`）
- 确认分区方案后开始安装

**Step 5：用户与 SSH**
- 设置用户名与密码（**记录下来，EnvPilot 需要**）
- **务必勾选 `Install OpenSSH server`** ← 关键，不勾选后续无法自动化

**Step 6：完成安装并重启**

### 2.3 安装后验证

```bash
uname -a                    # 应显示 x86_64
lsb_release -a             # 应显示 Ubuntu 22.04.x LTS
systemctl status ssh       # 应为 active (running)
```

### 2.4 确认 root SSH 可用

EnvPilot 默认使用 root 或具 sudo 权限的账号。若使用普通用户，请确认该用户可免密 sudo：

```bash
sudo -n true && echo "sudo 免密 OK"
```

---

## 3. 阶段二：BIOS 与 CPU 性能配置（人工）🖐️

> 可选环节。需要极致推理性能时开启，普通开发机可跳过。

**步骤**
1. 重启服务器，进入 BIOS（多为 `DEL` / `F11`）
2. 找到 `CPU 超频 / Performance / Power Management`
3. 启用性能模式，保存退出（`F10`）

**NVIDIA GPU 机器的额外注意项**
- 确认 **Above 4G Decoding** 已开启（多卡 GPU 必需）
- 确认 **Resizable BAR** 状态（影响部分卡性能）
- 确认 PCIe 链路速率设置为最高档（Gen4 / Gen5）

**注意事项**
- 超频显著增加功耗与发热，确认机房散热能力
- 超频后建议用 `nvidia-smi` 观察 GPU 温度与降频情况
- 具体型号 BIOS 选项参考：<https://3ms.huawei.com/km/blogs/details/15154261>

---

## 4. 阶段三：管理网口配置（人工）🖐️

这一步让机器**能被网络访问到**，是后续所有自动化的前提。

**步骤**
1. 在 BMC 远程控制台登录系统
2. 查看网卡：`ip a`，确认管理网口名称
3. 配置静态 IP（与运维确认规划）：

```bash
# 方法一：netplan（Ubuntu 22.04 推荐）
sudo vim /etc/netplan/00-installer-config.yaml
```

```yaml
network:
  version: 2
  renderer: networkd
  ethernets:
    enp1s0:                          # 改成实际管理网卡名
      addresses:
        - 141.111.32.56/21
      routes:
        - to: default
          via: 141.111.32.1
      nameservers:
        addresses: [7.192.71.241, 7.192.71.4]
```

```bash
sudo chmod 600 /etc/netplan/00-installer-config.yaml
sudo netplan apply
```

4. 验证：`ping <网关>`，从其他机器 `ssh <用户>@<IP>`

> 📌 **把这个管理 IP 记下来**，阶段四要用。
>
> 📌 业务网卡（多网口、大网 141.x）**不用手工配**，阶段五的「网络配置」任务会自动完成。

---

## 5. 阶段四：机器登记与纳管（EnvPilot）🤖

### 5.1 登记机器

**路径**：EnvPilot →「机器列表」→「新增机器」

| 字段 | 填写说明 |
|:---|:---|
| 主机名称 | 如 `gpu-node-01`（**全局唯一**） |
| IP | 阶段三配置的管理 IP |
| 架构 | **x86_64** |
| 环境类型 | **CUDA** |
| CPU / 内存 | 可留空，后续采集任务自动回填 |
| SSH 端口 | 默认 22 |
| SSH 用户名 | 安装时创建的用户 |
| SSH 密码 | 对应用户密码 |

> ⚠️ **架构必须选 x86_64、环境类型必须选 CUDA**。
> 平台据此选择正确的脚本分支：选错会导致执行 x86 的脚本时找不到匹配配置，或 NVIDIA 驱动任务不可选。
>
> ⚠️ SSH 密码当前为**明文存储**，请确保数据库文件访问受控。

### 5.2 验证 SSH 连通性

机器详情页 →「测试连接」→ 确认成功。

### 5.3 加入资源池（推荐）

「资源池」→ 新建（如 `CUDA 训练池`）→「加入机器」

> 加入池后可对整个池批量下发任务。

### 5.4 采集机器信息

「任务管理」→ 新建 → 类型「机器信息采集」→ 目标选机器 → 创建 →「触发执行」

执行后，OS / CPU / 内存 / 硬件信息自动回填到台账。

---

## 6. 阶段五：环境初始化（EnvPilot 任务）🤖

> **必须严格按 1→2→3→4 顺序执行**，后一步依赖前一步。
> 都在「任务管理 → 新建任务 → 类型选「环境初始化」→ 选子类型」中创建。

### 6.1 顺序总览

```
① 网络配置 → ② 镜像源配置 → ③ Docker 安装 → ④ K8S 节点初始化
```

### 6.2 ① 网络配置

**执行子类型**：「**网络配置**」

**它做了什么**（x86 走 netplan 方案）：
1. 读取机器管理 IP，取最后一段数字
2. 在脚本内联的 `NETPLAN_TABLE` 中查找该末段对应的网卡规划（如 `141.111.32.56` → `56` 行）
3. 渲染生成完整 netplan 配置，写入 `/etc/netplan/00-installer-config.yaml`
4. `chmod 600` 设置权限
5. `netplan apply` 使配置生效

**执行前确认**：
- 平台 IP 与真实管理 IP 一致
- **该 IP 末段已存在于脚本的 `NETPLAN_TABLE` 中**

> ⚠️ **重要限制**：网卡规划表内联在脚本里，当前只包含 `56` / `58` / `60` / `62` 四个节点。
> **新节点上线前，必须在 `scripts/envpilot.sh` 的 `NETPLAN_TABLE` 中追加一行**，否则任务会报「未找到匹配的网卡规划」。

**新节点规划行格式**（参考脚本内已有行）：

```
末段 | DNS模式(0/1) | 接口规划
```

其中「接口规划」用 `;` 分隔多个网卡，每个网卡是 `接口名 地址[/前缀] [MTU]`，
可用逗号给同一网卡配多个地址：

```
56|0|enp25s0f0np0 192.168.1.21/24,192.168.10.21/24;enp25s0f1np1 192.168.90.101/24 5500;ens10f0 141.111.32.56/21;ens10f1 100.102.249.46/24
```

| 网卡类型 | 规划 | 示例 |
|:---|:---|:---|
| `enp*s0f0np0` | 参数面 / 计算面 IP | `192.168.1.21/24` |
| `enp*s0f1np1` | 存储面 IP，**MTU 5500** | `192.168.90.101/24 5500` |
| `ens10f0` | 大网 IP | `141.111.32.56/21` |
| `ens10f1` | 管理网 IP | `100.102.249.46/24` |

> ⚠️ **高风险提示**：该任务会重建 netplan 配置并应用。配置错误**可能导致 SSH 断开、机器失联**。
> 建议 BMC 控制台保持会话，以便失联时救援。

### 6.3 ② 镜像源配置

**执行子类型**：「**镜像源配置**」

**它做了什么**（x86 走 apt 方案）：
1. 镜像源由任务创建时的「镜像源」参数决定，直接传给脚本 `--agent`
   - `internal` → `http://mirrors.tools.huawei.com/ubuntu/`（内网）
   - `huaweicloud` → `http://mirrors.huaweicloud.com/ubuntu/`（公网）
2. 写入 jammy / jammy-updates / jammy-security / universe / multiverse / backports 全套条目
3. `apt update` 刷新缓存

**如何切换源**：新建任务时在执行参数里选择「镜像源」，**无需修改任何文件**。

**验证**：任务日志中 `apt update` 无 `Failed to fetch` 即成功。

> 💡 外网受限环境请务必先用 `internal`，否则 apt update 会超时。

### 6.4 ③ Docker 安装

**执行子类型**：「**Docker 安装**」

**它做了什么**：
1. 检测已装则跳过（幂等）
2. 从 NFS 取 `docker-24.0.9-x86.tgz`
3. 解压到临时目录 → 拷贝二进制到 `/usr/bin/`
4. 创建 `docker.service`（数据目录 `/data/docker`）
5. `systemctl enable --now docker`
6. 把登录用户加入 docker 组

**执行后验证**：
```bash
docker --version
docker info | grep "Docker Root Dir"   # /data/docker
systemctl is-active docker             # active
```

### 6.5 ④ K8S 节点初始化

**执行子类型**：「**K8S 节点初始化**」

**它做了什么**：
1. 关闭 firewalld、清 iptables、关 SELinux、关 swap（含 `/etc/fstab` 注释）
2. 设置主机名（取任务参数「节点主机名」，留空则保持目标机当前主机名）
3. 加载 `overlay` / `br_netfilter`
4. sysctl 调优
5. 时区设 Asia/Shanghai + chrony 时间同步
6. 安装 runc
7. 安装 containerd（SystemdCgroup + 阿里 pause 镜像）
8. **若检测到 `nvidia-ctk` 则自动配置 GPU runtime**
9. 创建 containerd 服务并启动
10. 安装 kube 组件 + conntrack / socat
11. 执行镜像加载与 registry init 脚本

**执行前确认**：
- 如需自定义主机名，在任务参数「节点主机名」中填写
- NFS 下有 runc / containerd / kube 二进制 / 镜像脚本

**执行后加入集群**：
```bash
# 主节点生成 join 命令
kubeadm token create --print-join-command

# 本节点执行（末尾加 cri-socket）
kubeadm join <主节点IP>:6443 --token <token> --discovery-token-ca-cert-hash <hash> \
  --cri-socket unix:///run/containerd/containerd.sock

# 主节点确认
kubectl get nodes
```

---

## 7. 阶段六：NVIDIA 驱动环境安装（EnvPilot 任务）🤖

**任务类型选「环境搭建」→ 执行子类型「NVIDIA 驱动环境安装」**
（仅 x86_64 + 环境类型 CUDA 的机器可选）

创建任务时需要选择**安装模式**：

| 模式 | 适用场景 | 要求 |
|:---|:---|:---|
| **在线**（online） | 机器可访问公网 | 能访问 NVIDIA 官方源 |
| **离线**（offline） | 内网 / 外网受限 | 所有安装包放在脚本同目录 |

### 7.1 它做了什么

1. **禁用 nouveau**（开源驱动，会与 NVIDIA 驱动冲突）
   - 写 `/etc/modprobe.d/blacklist-nouveau.conf`
   - 更新 initramfs
2. **安装 NVIDIA 驱动**
   - 在线：从官方源安装
   - 离线：自动扫描目录匹配前缀 `NVIDIA-Linux-x86_64*`
3. **安装 CUDA Toolkit**（前缀 `cuda_`）
4. **安装 Fabric Manager**（前缀 `nvidia-fabricmanager`）← NVSwitch / 多卡互联必需
5. **配置持久化服务** `nvidia-persistenced`
6. **安装 Container Toolkit**
   - `libnvidia-container1` / `libnvidia-container-tools`
   - `nvidia-container-toolkit-base` / `nvidia-container-toolkit`
7. **对接容器运行时**
   - 有 Docker → `nvidia-ctk runtime configure --runtime=docker` + 重启
   - 有 containerd → `nvidia-ctk runtime configure --runtime=containerd` + 重启

### 7.2 离线模式的文件准备

离线模式下，脚本会在**「离线安装包目录」参数指定路径**（留空则用脚本默认目录）下扫描安装包。
请在任务创建时填写「离线安装包目录」，并把以下文件放进去：

| 文件前缀 | 内容 |
|:---|:---|
| `NVIDIA-Linux-x86_64` | GPU 驱动 `.run` |
| `cuda_` | CUDA Toolkit `.run` |
| `nvidia-fabricmanager` | Fabric Manager `.deb` |
| `libnvidia-container1` | 容器运行时库 |
| `libnvidia-container-tools` | 容器运行时工具 |
| `nvidia-container-toolkit-base` | Toolkit 基础包 |
| `nvidia-container-toolkit` | Toolkit 主包 |

> ⚠️ 离线模式会**逐个校验**上述文件，缺任何一个都会列出缺失清单并退出。
>
> 💡 与旧版本不同，当前单文件脚本**已去掉交互式确认**，可直接用于远程批量执行，不会再卡住任务。

### 7.3 执行后验证

```bash
nvidia-smi                       # 显示 GPU 列表、驱动版本、CUDA 版本
nvcc --version                   # CUDA 编译器版本
systemctl status nvidia-persistenced
nvidia-ctk --version
```

**关键要求**：
- `nvidia-smi` 显示的 **CUDA Version** 必须 ≥ 后续安装的 PyTorch CUDA 版本
- 若 `nvidia-smi` 报 `Driver/library version mismatch`，说明装了新驱动但没重启，**执行 reboot**

---

## 8. 阶段七：网卡驱动与流控配置 🤖

> 单机训练可只装驱动；**多机分布式训练必须配置流控**。

### 8.1 Mellanox OFED 驱动安装

**执行子类型**：「**Mellanox OFED 驱动安装**」

**它做了什么**：
- 解压 OFED 驱动包到临时目录
- 安装编译依赖
- `mlnxofedinstall --with-nfsrdma --without-fw-update --force --add-kernel-support`
- `dracut -f` 更新 initramfs
- 重启 `openibd`

**验证**：
```bash
ofed_info -s        # OFED 版本
ibdev2netdev        # 端口映射，状态 Link Up
```

### 8.2 流控 / QoS 配置

**执行子类型**：「**流控 / QoS 配置**」→ 网卡厂商选 **Mellanox（MLNX）**

**它做了什么**（NVIDIA 平台）：
1. 检测到 `nvidia-smi` → 判定为 Nvidia 平台
2. `ibdev2netdev` 获取 IB ↔ 网卡映射
3. 对每张网卡下发：

| 参数 | NVIDIA 平台取值 |
|:---|:---|
| PFC | `0,0,0,0,1,0,0,0`（仅优先级 4 开启） |
| prio_tc | `0,0,0,0,1,0,0,0` |
| ETS 权重 | `10,90,0,0,0,0,0,0` |
| trust | `dscp` |
| RoCE ToS | `128` |

> 💡 NVIDIA 与 Ascend 平台的 QoS 参数**不同**（PFC 优先级、ETS 权重都不一样），脚本会自动按平台选对应参数。

**验证**：
```bash
mlnx_qos -i <网卡名>
# 确认 priority 4 PFC enabled，trust state: dscp
```

---

## 9. 阶段八：环境验证与配置登记 🤖

### 9.1 执行健康巡检

「健康检查」→ 选机器 →「巡检」（或「一键巡检」全部）

真实 SSH 采集判定 **7 项**：SSH 连通性、内存、磁盘、GPU 状态、GPU 驱动版本、网卡驱动、Docker 状态。

### 9.2 登记环境配置

「环境配置」→「新增配置」

| 字段 | 填写示例 |
|:---|:---|
| 配置名称 | `CUDA 12.1 + PyTorch 2.3 标准训练环境` |
| CUDA 版本 | `12.1` |
| Driver 版本 | `535.104.05` |
| Python 版本 | `3.10` |
| PyTorch 版本 | `2.3.0+cu121` |
| 环境变量 | `export CUDA_VISIBLE_DEVICES=0,1,2,3` |
| 绑定对象 | 绑定到机器或资源池 |

> 这是团队的「环境字典」，避免版本错配。**多个版本并存时务必登记清楚**。

---

## 10. 阶段九：PyTorch 安装与验证（人工登录操作）

### 10.1 安装 PyTorch

根据 `nvidia-smi` 显示的 CUDA Version 选择对应的 PyTorch 轮子：

```bash
# 示例：CUDA 12.1
pip install torch==2.3.0 --index-url https://download.pytorch.org/whl/cu121
```

> ⚠️ **版本必须匹配**：`nvidia-smi` 显示 CUDA 12.1，就装 `cu121` 的包。
> 装 `cu118` 可以向下兼容，但装 `cu124` 会因驱动过旧而失败。
>
> 💡 内网环境请配置好 pip 源，或提前把 wheel 包放到 NFS。

### 10.2 验证

```bash
python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.device_count())"
```

**预期输出**：`2.3.0+cu121 True 8`（卡数按实际）

### 10.3 更深一层验证（推荐）

```python
import torch
print(torch.cuda.get_device_name(0))     # GPU 型号
a = torch.randn(1000, 1000).cuda()
b = torch.randn(1000, 1000).cuda()
print((a @ b).sum().item())              # 能跑通即计算正常
```

---

## 11. 阶段十：持续巡检与故障处理 🤖

### 11.1 日常巡检

- 「健康检查」→「一键巡检」批量巡检
- 「环境总览」看异常机器清单

### 11.2 故障处理流程

```
环境总览发现异常
        ↓
点「故障修复」→ 创建「故障修复」任务（子类型：通用故障排查与修复）
        ↓
自动逐项检查：磁盘 / 内存 / Docker / containerd / GPU / 网卡驱动 / 时间同步
        ↓
自动恢复：重启停摆的 Docker / containerd
        ↓
查看日志结论 → 点「重新巡检」确认
```

### 11.3 典型故障速查

| 现象 | 排查方向 |
|:---|:---|
| `nvidia-smi` 无输出 | 驱动未装 / nouveau 未禁 / 需重启 |
| `Driver/library version mismatch` | 装了新驱动未重启，执行 `reboot` |
| GPU 掉卡（卡数变少） | 硬件故障 / PCIe 问题 / 检查 `dmesg` |
| 多机训练带宽低 | 流控未配 / OFED 驱动版本不一致 / 交换机 PFC 未同步配置 |
| `torch.cuda.is_available()` 为 False | PyTorch 版本与 CUDA 不匹配 / 驱动异常 |
| 容器内看不到 GPU | `nvidia-ctk runtime configure` 未执行 / 未重启 Docker |

---

## 附录 A：任务执行顺序速查表

新机上线，按这个表从上到下依次点：

| 序号 | 任务类型 | 执行子类型 | 前置条件 | 预计耗时 |
|:---:|:---|:---|:---|:---:|
| 1 | 机器信息采集 | — | SSH 凭据已配 | 10 秒 |
| 2 | 环境初始化 | 网络配置 | **已准备对应 `config_<末段>.yaml`** | 1 分钟 |
| 3 | 环境初始化 | 镜像源配置 | 网络已通 | 1~2 分钟 |
| 4 | 环境初始化 | Docker 安装 | NFS 已挂载 | 1~2 分钟 |
| 5 | 环境初始化 | K8S 节点初始化 | 上面 2~4 完成 | 5~10 分钟 |
| 6 | 环境搭建 | NVIDIA 驱动环境安装 | 驱动包已备（离线） | 15~30 分钟 |
| 7 | 环境搭建 | Mellanox OFED 驱动安装 | NFS 有驱动包 | 10~20 分钟 |
| 8 | 环境搭建 | 流控 / QoS 配置 | 网卡驱动已装 | 1 分钟 |
| 9 | 健康检查 | — | 全部完成 | 1 分钟/台 |
| 10 | — | PyTorch 安装（人工） | — | 5~10 分钟 |

> ⚠️ **顺序不可颠倒**：NVIDIA 驱动必须在 Docker / containerd 之前装好，
> 否则 `nvidia-ctk` 无法对接运行时，容器内将看不到 GPU。

---

## 附录 B：常见问题

**Q1：任务一直「执行中」不动，日志停在「上传脚本」？**
SSH 不通或密码错误。检查机器详情页「测试连接」。
若平台重启过，卡住任务不会自动恢复（后台线程已随进程结束），需点「重新执行」。

**Q2：网络配置任务报「未找到匹配文件 config_XX.yaml」？**
x86 网络配置**依赖预置文件按 IP 末段匹配**。新节点必须先新增对应配置文件，参见 6.2 节。

**Q3：镜像源配置后 apt install 全部失败？**
① 确认 `agent` 选的是 `internal`（内网环境）
② 手工 `curl -I http://mirrors.tools.huawei.com/ubuntu/` 测连通
③ 检查 `sources.list` 是否为 jammy 版本

**Q4：NVIDIA 驱动安装失败，提示 nouveau 冲突？**
脚本会禁 nouveau，但**需要重启才生效**。执行 `reboot` 后再重跑任务。

**Q5：离线模式一直卡住不动？**
离线模式有**交互式 `y/n` 确认**。远程执行时若无输入会挂起。
建议：确认文件齐全后，直接在目标机本地执行，或改用在线模式。

**Q6：K8S 初始化后 Pod 无法使用 GPU？**
① 确认 `nvidia-ctk runtime configure --runtime=containerd` 已执行
② 确认 containerd 已重启
③ 确认已部署 NVIDIA device plugin（`kubectl get ds -n kube-system`）

**Q7：多机训练带宽远低于预期？**
按顺序排查：① OFED 驱动版本是否集群一致 ② `ibdev2netdev` 是否 Link Up
③ PFC 是否生效（`mlnx_qos -i <网卡>`）④ 交换机侧 PFC 与 DSCP trust 是否与主机一致
⑤ 用 `ib_write_bw` 做点对点带宽基线测试

**Q8：`nvidia-smi` 显示的 CUDA Version 和实际装的 CUDA 不一样？**
`nvidia-smi` 显示的是**驱动支持的最高 CUDA 版本**，不是实际安装的版本。
实际版本用 `nvcc --version` 或 `cat /usr/local/cuda/version.json` 查看。
