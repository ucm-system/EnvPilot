"""
本地启动入口：python run.py

用法：
  python run.py            # 默认 0.0.0.0:8000
  python run.py 8001       # 指定端口
  环境变量 ENVPILOT_PORT 也可指定端口（优先级低于命令行参数）

访问：http://<ip>:<port>
"""
import os
import sys

import uvicorn

if __name__ == "__main__":
    port = 8000
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    else:
        port = int(os.environ.get("ENVPILOT_PORT", "8000"))
    print(f"[EnvPilot] 启动服务：http://0.0.0.0:{port}  （按 Ctrl+C 停止）")
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
