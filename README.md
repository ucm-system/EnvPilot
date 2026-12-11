# EnvPilot 研发测试环境管理平台

轻量级研发测试环境 Web 管理平台：统一纳管 GPU/NPU 服务器资源、资源池与环境配置，基于 SSH 对真实机器执行健康巡检与信息采集，内置任务管理与使用文档。

**开箱即用**：FastAPI + Jinja2 + Bootstrap + SQLAlchemy + SQLite，无前端工程、无 Node、无打包流程，Python 直接启动。

---

## 功能总览

| 模块 | 功能 |
| --- | --- |
| 📊 环境总览 | 机器/资源池统计卡片、最近巡检、最近任务、异常机器清单，支持点击跳转 |
| 🖥 机器列表 | 增删改查、搜索筛选（状态/环境类型/架构/资源池）、机器详情（硬件/系统/绑定配置/巡检历史）、SSH 连通性测试 |
| 🗂 资源池 | 创建/编辑/删除、机器加入移出、池健康概览、池绑定配置 |
| ⚙️ 环境配置 | CUDA / Driver / CANN / Python / PyTorch / 环境变量登记，绑定机器或资源池（仅存储展示，不下发） |
| 🩺 健康检查 | **基于 SSH 的真实巡检**：内存 / 磁盘 / NPU-GPU 状态与驱动版本 / 网卡驱动版本 / Docker 配置，巡检记录留痕，异常机器一键创建故障修复任务 |
| 📋 任务管理 | 五类任务（机器信息采集 / 健康检查 / 环境搭建 / 环境初始化 / 故障修复）、目标选单机或资源池、实时日志、状态流转 |
| 📖 使用文档 | 读取项目 `docs/` 下 Markdown 渲染展示（只读），按分类浏览 |

### 巡检检查项（真实采集）

| 检查项 | 实现方式 | 异常判定 |
| --- | --- | --- |
| SSH 连通性 | TCP + paramiko 登录验证 | 端口不通 / 认证失败 |
| 内存使用率 | /proc/meminfo | > 90% |
| 磁盘使用率 | df -P（/ 与 /data，含容量数值） | > 90% |
| NPU/GPU 状态 | Ascend: `npu-smi info`；CUDA: `nvidia-smi` | 命令无响应 / 无加速卡 |
| NPU/GPU 驱动版本 | `npu-smi info -v`、`driver/version.info`（含固件版本）；`nvidia-smi` 查询 | 版本不可读 |
| 网卡驱动版本 | `ethtool -i` 逐物理网卡（驱动名 + 版本 + up/down 状态） | ethtool 缺失 / 无法读取 |
| Docker 配置 | 是否安装 + 服务运行 + 开机自启 + 版本 | 未安装 / 未运行 |

每项结果输出具体查到的版本与数值，末尾自动生成「巡检总结」（共 X 项：Y 正常 / Z 异常及明细）。

---

## 快速开始

### 方式一：Python 直接启动（推荐试用）

要求：Python 3.10+

```bash
cd envpilot

# 1. 安装依赖（内网可用镜像源）
pip install -r requirements.txt
# pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 启动（默认 0.0.0.0:8000）
python run.py

# 指定端口
python run.py 8001
```

浏览器访问 `http://<ip>:8000`。首次启动自动建表并写入示例数据（3 资源池 / 8 机器 / 3 配置 / 巡检记录 / 历史任务）。

### 方式二：Docker

```bash
docker build -t envpilot:latest .

docker run -d --name envpilot \
  -p 8000:8000 \
  -v /data/envpilot:/app/data \
  --restart unless-stopped \
  envpilot:latest
```

或使用 docker compose：`docker compose up -d`

多架构镜像（x86_64 + ARM64）：

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t <registry>/envpilot:v1.0.0 --push .
```

### 方式三：Kubernetes

```bash
# 修改 k8s.yaml 中 image 为实际仓库地址后部署
kubectl apply -f k8s.yaml
kubectl get pods -l app=envpilot
```

访问：`http://<任意节点IP>:30800`（NodePort 可在 k8s.yaml 调整）。PVC 持久化 SQLite，Pod 重建不丢数据；Deployment 固定 1 副本 + Recreate 策略（单文件库避免双写）。

---

## 使用指南

### 1. 纳管机器

「机器列表 → 新增机器」填写主机名、IP、架构（x86_64 / ARM64）、环境类型（CUDA / Ascend / 通用）及 SSH 端口 / 用户名 / 密码。

> SSH 凭据用于真实巡检与信息采集；不填则仅支持 TCP 连通性测试。保存后可用「测试连接」按钮验证。

### 2. 健康巡检

「健康检查」页对已配置 SSH 的机器点「巡检」，或点「一键巡检全部机器」（并行执行）。结果含 7 项检查明细与巡检总结，异常机器可一键创建故障修复任务（任务跑完后可重新巡检确认）。

### 3. 信息采集

「任务管理 → 新建任务」选「机器信息采集」并指定目标机器，触发执行。已配置 SSH 的机器会真实回写台账（操作系统 / 架构 / CPU / 内存 / 加速卡型号）；未配置的走模拟采集。

### 4. 资源池与环境配置

按团队场景建池（如 CUDA 测试资源池、Ascend 测试资源池），机器加入/移出池；环境配置登记版本信息并绑定机器或池，机器详情页可直接查看绑定配置。

### 5. 平台文档

「使用文档」展示 `docs/` 目录下的 Markdown（环境搭建指南、版本说明、FAQ），按分类浏览。

---

## 真实巡检的工作原理

```
平台（paramiko，纯 Python SSH 实现）
   │  SSH 登录（机器编辑页配置的端口/用户名/密码）
   ▼
目标机器上执行只读命令采集：
   /proc/meminfo、df -P、npu-smi info / nvidia-smi、
   ethtool -i、docker --version、systemctl is-active docker ...
   │  只读不改动目标机任何状态
   ▼
结果落库（巡检记录）+ 页面展示（各项数值/版本 + 巡检总结）
```

- 平台侧无需安装 ssh 客户端（paramiko 纯 Python 实现，Windows / Linux 均可运行）
- 未配置 SSH 凭据的机器无法巡检（按钮置灰并有提示）
- 巡检过程意外异常时自动以同结构模拟结果兜底，流程不中断

---

## 目录结构

```
envpilot/
├── app/
│   ├── main.py            # 应用入口（路由注册、静态资源、启动钩子）
│   ├── database.py        # SQLAlchemy 引擎 / 会话 / 建表 / 轻量迁移 / WAL 优化
│   ├── models.py          # ORM 模型（机器/资源池/配置/巡检记录/任务）
│   ├── templating.py      # Jinja2 模板配置与公共过滤器
│   ├── real_check.py      # 真实巡检与采集（paramiko + 只读命令）
│   ├── health_sim.py      # 巡检入口（真实/模拟兜底自动选择）
│   ├── executor.py        # 任务执行器（后台线程，run_real_script 为二期扩展点）
│   ├── seed.py            # 首次启动示例数据（幂等）
│   ├── routers/           # 各模块路由
│   ├── templates/         # Jinja2 页面模板
│   └── static/            # css/js + 本地化 Bootstrap（离线内网可用）
├── docs/                  # 平台内展示的使用文档（Markdown，按分类分目录）
├── scripts/               # 运维脚本目录
│   └── envpilot.sh        # 单文件运维脚本（网络/镜像源/Docker/K8S/驱动/流控）
├── data/                  # SQLite 数据目录（gitignore，部署时挂载持久化）
├── requirements.txt
├── Dockerfile             # 多架构镜像（amd64 / arm64）
├── docker-compose.yml
├── k8s.yaml               # Deployment + Service(NodePort) + PVC
└── run.py                 # 本地启动入口（支持端口参数）
```

---

## 配置说明

| 配置项 | 默认值 | 修改方式 |
| --- | --- | --- |
| 服务端口 | 8000 | `python run.py <port>` 或环境变量 `ENVPILOT_PORT` |
| SQLite 路径 | `data/envpilot.db` | 环境变量 `ENVPILOT_DB`（Docker/K8s 指向挂载卷） |
| 容器时区 | Asia/Shanghai | Dockerfile 内 TZ |
| K8s NodePort | 30800 | k8s.yaml |

---

## 真实运维执行（envpilot.sh）

环境搭建 / 环境初始化 / 故障修复三类任务通过 SSH 推送到目标机真实执行，运维逻辑全部收敛在 **单文件脚本 `scripts/envpilot.sh`** 中：

```bash
bash scripts/envpilot.sh <command> [--arch x86|arm] [其他选项]
```

| 子命令 | 能力 | 任务类型 | 执行子类型 |
| --- | --- | --- | --- |
| `network` | 网络配置 | 环境初始化 | 网络配置 |
| `mirror` | 镜像源配置 | 环境初始化 | 镜像源配置 |
| `docker` | Docker 安装 | 环境初始化 | Docker 安装 |
| `k8s` | K8S 节点初始化 | 环境初始化 | K8S 节点初始化 |
| `driver-mlnx` | Mellanox OFED 驱动 | 环境搭建 | Mellanox OFED 驱动安装 |
| `driver-ascend` | Ascend HDK 驱动 | 环境搭建 | Ascend HDK 驱动安装 |
| `driver-1823` | 1823 网卡驱动 | 环境搭建 | 1823 网卡驱动安装 |
| `driver-nvidia` | NVIDIA 驱动环境 | 环境搭建 | NVIDIA 驱动环境安装 |
| `flow-control` | 流控 / QoS | 环境搭建 | 流控 / QoS 配置 |
| `bandwidth` | 带宽测试 | （脚本直接调用） | — |

子类型与脚本子命令的映射定义在 `app/task_kinds.py`，差异点通过命令行参数传递：

| 参数 | 用途 | 对应任务参数 |
| --- | --- | --- |
| `--arch` | 目标架构 | 自动由机器台账转换 |
| `--agent` | 镜像源 | 「镜像源」 |
| `--hostname` | 节点主机名 | 「节点主机名」 |
| `--mode` / `--driver-dir` | NVIDIA 安装模式与包目录 | 「安装模式」/「离线安装包目录」 |
| `--kind` / `--ifaces` | 流控厂商与网卡列表 | 「网卡厂商」/「1823 网卡接口列表」 |

> ⚠️ **新节点上线前**：需在 `scripts/envpilot.sh` 的 `NETPLAN_TABLE`（x86）或 `ARM_IFCFG_TABLE`（ARM）中追加该节点的网卡规划行。

---

## 常见问题

- **样式错乱 / 图标显示方块**：确认 `app/static/vendor/` 完整（Bootstrap 与图标字体已本地化，内网离线可用）；浏览器 Ctrl+F5 强刷
- **巡检按钮置灰**：巡检基于 SSH，先在机器编辑页配置 SSH 用户名与密码
- **网卡驱动版本读不到**：目标机安装 ethtool（`yum install ethtool` / `apt install ethtool`）
- **数据丢失**：数据在 SQLite 文件中，容器部署务必挂载 `/app/data`
- **重置示例数据**：停止服务 → 删除 `data/envpilot.db` → 重启
- 更多见「使用文档」模块或 [docs/FAQ/常见问题.md](docs/FAQ/常见问题.md)

## 安全说明

- `data/` 目录（含 SQLite 与 SSH 凭据）已在 `.gitignore` 中排除，不会进入代码仓库
- SSH 密码一期明文存储于 SQLite，仅建议内网测试环境使用；生产环境建议改用密钥认证并对凭据加密
- 巡检对目标机器仅执行只读命令，不改动任何状态
