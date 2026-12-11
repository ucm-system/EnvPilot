"""
模拟数据初始化：仅在数据库为空（首次启动）时写入示例数据，保证页面开箱即用。

包含：3 个资源池、8 台机器（覆盖 CUDA / Ascend / 通用、x86_64 / ARM64、各状态）、
3 份环境配置、若干历史巡检记录、若干历史任务（含成功 / 失败示例）。
"""
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app import models
import json


def seed_if_empty() -> None:
    db: Session = SessionLocal()
    try:
        if db.query(models.Machine).count() > 0:
            return  # 已有数据，跳过

        now = datetime.now()

        # ---------------- 资源池 ----------------
        pool_cuda = models.Pool(name="CUDA 测试资源池", description="GPU（NVIDIA）测试机器池，用于 CUDA 场景验证")
        pool_ascend = models.Pool(name="Ascend 测试资源池", description="NPU（华为昇腾）测试机器池，用于 CANN / torch-npu 场景")
        pool_dev = models.Pool(name="通用开发资源池", description="研发日常开发调试机器")
        db.add_all([pool_cuda, pool_ascend, pool_dev])
        db.flush()  # 拿到自增 id

        # ---------------- 机器 ----------------
        m1 = models.Machine(hostname="gpu-node-01", ip="192.168.10.11", cpu="16C", memory="64G",
                            arch="x86_64", env_type="CUDA", os_info="Ubuntu 22.04 LTS",
                            hardware_info="NVIDIA T4 x2", status="normal", pool_id=pool_cuda.id)
        m2 = models.Machine(hostname="gpu-node-02", ip="192.168.10.12", cpu="32C", memory="128G",
                            arch="x86_64", env_type="CUDA", os_info="Ubuntu 20.04 LTS",
                            hardware_info="NVIDIA A100 80G x1", status="abnormal", pool_id=pool_cuda.id)
        m3 = models.Machine(hostname="gpu-node-03", ip="192.168.10.13", cpu="16C", memory="64G",
                            arch="x86_64", env_type="CUDA", os_info="Ubuntu 22.04 LTS",
                            hardware_info="NVIDIA A30 x2", status="unknown", pool_id=pool_cuda.id)
        m4 = models.Machine(hostname="npu-node-01", ip="192.168.20.11", cpu="96C", memory="256G",
                            arch="ARM64", env_type="Ascend", os_info="openEuler 22.03 LTS",
                            hardware_info="Atlas 300I Duo x1", status="normal", pool_id=pool_ascend.id)
        m5 = models.Machine(hostname="npu-node-02", ip="192.168.20.12", cpu="96C", memory="256G",
                            arch="ARM64", env_type="Ascend", os_info="openEuler 22.03 LTS",
                            hardware_info="Atlas 800T A2 x1", status="abnormal", pool_id=pool_ascend.id)
        m6 = models.Machine(hostname="dev-node-01", ip="192.168.30.11", cpu="8C", memory="16G",
                            arch="x86_64", env_type="通用", os_info="CentOS 7.9",
                            hardware_info="无加速卡", status="normal", pool_id=pool_dev.id)
        m7 = models.Machine(hostname="dev-node-02", ip="192.168.30.12", cpu="8C", memory="16G",
                            arch="ARM64", env_type="通用", os_info="Kylin V10 SP3",
                            hardware_info="无加速卡", status="normal", pool_id=pool_dev.id)
        m8 = models.Machine(hostname="dev-node-03", ip="192.168.30.13", cpu="4C", memory="8G",
                            arch="x86_64", env_type="通用", os_info="Ubuntu 22.04 LTS",
                            hardware_info="无加速卡", status="unknown", pool_id=None)
        db.add_all([m1, m2, m3, m4, m5, m6, m7, m8])
        db.flush()

        # ---------------- 环境配置 ----------------
        cfg1 = models.EnvConfig(
            name="CUDA 12.1 标准测试环境", cuda_version="12.1", driver_version="535.104.05",
            python_version="3.10", pytorch_version="2.3.0+cu121",
            env_vars="export PATH=/usr/local/cuda/bin:$PATH\nexport LD_LIBRARY_PATH=/usr/local/cuda/lib64:$LD_LIBRARY_PATH\nexport CUDA_VISIBLE_DEVICES=0,1",
            target_type="pool", pool_id=pool_cuda.id)
        cfg2 = models.EnvConfig(
            name="CANN 8.0 标准测试环境", cann_version="8.0.RC2", driver_version="24.1.rc2",
            python_version="3.10", pytorch_version="2.3.0（torch-npu 适配）",
            env_vars="source /usr/local/Ascend/ascend-toolkit/set_env.sh\nexport ASCEND_VISIBLE_DEVICES=0,1",
            target_type="pool", pool_id=pool_ascend.id)
        cfg3 = models.EnvConfig(
            name="通用 Python 3.10 基础环境", python_version="3.10.12",
            pytorch_version="2.1.0（CPU）",
            env_vars="export PYENV_ROOT=/opt/pyenv\nexport WORK_HOME=/data/workspace",
            target_type="machine", machine_id=m6.id)
        db.add_all([cfg1, cfg2, cfg3])

        # ---------------- 历史巡检记录（与机器状态一致） ----------------
        def detail(ssh, cpu, mem, disk, comp):
            return json.dumps([
                {"item": "SSH 连通性", "status": ssh[0], "msg": ssh[1]},
                {"item": "CPU 使用率", "status": cpu[0], "msg": cpu[1]},
                {"item": "内存使用率", "status": mem[0], "msg": mem[1]},
                {"item": "磁盘使用率", "status": disk[0], "msg": disk[1]},
                {"item": "环境关键组件", "status": comp[0], "msg": comp[1]},
            ], ensure_ascii=False)

        ok_ssh = ("normal", "22 端口连接正常")
        recs = [
            models.HealthCheckRecord(machine_id=m1.id, check_time=now - timedelta(hours=2), result="normal",
                                     reason="", detail=detail(ok_ssh, ("normal", "当前 23%（阈值 90%）"),
                                     ("normal", "当前 46%（阈值 90%）"), ("normal", "/ 分区当前 55%（阈值 90%）"),
                                     ("normal", "NVIDIA 驱动 / CUDA Runtime 正常"))),
            models.HealthCheckRecord(machine_id=m2.id, check_time=now - timedelta(hours=1), result="abnormal",
                                     reason="磁盘使用率过高（95%）；环境关键组件异常",
                                     detail=detail(ok_ssh, ("normal", "当前 31%（阈值 90%）"),
                                     ("normal", "当前 52%（阈值 90%）"), ("abnormal", "/ 分区当前 95%（阈值 90%）"),
                                     ("abnormal", "nvidia-smi 无响应，驱动异常"))),
            models.HealthCheckRecord(machine_id=m4.id, check_time=now - timedelta(hours=3), result="normal",
                                     reason="", detail=detail(ok_ssh, ("normal", "当前 18%（阈值 90%）"),
                                     ("normal", "当前 39%（阈值 90%）"), ("normal", "/ 分区当前 42%（阈值 90%）"),
                                     ("normal", "NPU 驱动 / CANN 正常"))),
            models.HealthCheckRecord(machine_id=m5.id, check_time=now - timedelta(minutes=30), result="abnormal",
                                     reason="SSH 连接失败",
                                     detail=detail(("abnormal", "SSH 连接超时/被拒绝"),
                                     ("normal", "无法采集（依赖 SSH）"), ("normal", "无法采集（依赖 SSH）"),
                                     ("normal", "无法采集（依赖 SSH）"), ("normal", "无法采集（依赖 SSH）"))),
            models.HealthCheckRecord(machine_id=m6.id, check_time=now - timedelta(hours=5), result="normal",
                                     reason="", detail=detail(ok_ssh, ("normal", "当前 12%（阈值 90%）"),
                                     ("normal", "当前 28%（阈值 90%）"), ("normal", "/ 分区当前 36%（阈值 90%）"),
                                     ("normal", "基础组件正常"))),
            models.HealthCheckRecord(machine_id=m7.id, check_time=now - timedelta(hours=6), result="normal",
                                     reason="", detail=detail(ok_ssh, ("normal", "当前 15%（阈值 90%）"),
                                     ("normal", "当前 33%（阈值 90%）"), ("normal", "/ 分区当前 48%（阈值 90%）"),
                                     ("normal", "基础组件正常"))),
        ]
        db.add_all(recs)

        # ---------------- 历史任务 ----------------
        t1 = models.Task(name="机器信息采集 - gpu-node-01", task_type="collect",
                         target_type="machine", machine_id=m1.id, status="success",
                         created_at=now - timedelta(days=1, hours=2),
                         started_at=now - timedelta(days=1, hours=2),
                         finished_at=now - timedelta(days=1, hours=1, minutes=58))
        t1.log = ("[10:00:01] 任务开始执行，目标：gpu-node-01(192.168.10.11)，CPU 16C，内存 64G\n"
                  "[10:00:02] 采集操作系统信息：Ubuntu 22.04 LTS\n"
                  "[10:00:03] 采集 GPU 信息：NVIDIA T4 x2\n"
                  "[10:00:04] 采集网络信息：内网 IP 192.168.10.11\n"
                  "[10:00:05] 信息采集完成，结果已写入机器台账\n")
        t2 = models.Task(name="健康检查 - gpu-node-02", task_type="health",
                         target_type="machine", machine_id=m2.id, status="success",
                         created_at=now - timedelta(hours=1), started_at=now - timedelta(hours=1),
                         finished_at=now - timedelta(minutes=59))
        t2.log = ("[11:00:01] 任务开始执行，目标：gpu-node-02(192.168.10.12)\n"
                  "[11:00:02] 巡检完成：异常（磁盘使用率过高、驱动异常）\n"
                  "[11:00:03] 结果已写入巡检记录\n")
        t3 = models.Task(name="环境搭建 - npu-node-01", task_type="setup",
                         target_type="machine", machine_id=m4.id, status="success",
                         created_at=now - timedelta(days=2), started_at=now - timedelta(days=2),
                         finished_at=now - timedelta(days=2, minutes=-6))
        t3.log = ("[09:30:01] 任务开始执行，目标：npu-node-01(192.168.20.11)\n"
                  "[09:30:02] 安装 CANN 工具包 ... OK\n"
                  "[09:30:05] 配置环境变量 ... OK\n"
                  "[09:30:07] 验证 npu-smi ... OK\n"
                  "[09:30:08] 环境搭建完成\n")
        t4 = models.Task(name="故障修复 - npu-node-02", task_type="repair",
                         target_type="machine", machine_id=m5.id, status="failed",
                         created_at=now - timedelta(minutes=25), started_at=now - timedelta(minutes=24),
                         finished_at=now - timedelta(minutes=23))
        t4.log = ("[11:35:01] 任务开始执行，目标：npu-node-02(192.168.20.12)\n"
                  "[11:35:02] 诊断异常原因 ... SSH 连接失败，无法远程修复\n"
                  "[11:35:03] 执行失败：脚本退出码 1（需检查网络或登录机器人工处理）\n")
        db.add_all([t1, t2, t3, t4])

        db.commit()
        print("[EnvPilot] 首次启动：模拟数据初始化完成（3 资源池 / 8 机器 / 3 配置 / 巡检记录 / 历史任务）")
    finally:
        db.close()
