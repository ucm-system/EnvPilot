"""
EnvPilot 应用入口

启动流程：
1. lifespan 启动时自动建表（init_db）+ 首次运行写入模拟数据（seed_if_empty）
2. 挂载静态资源、注册各模块路由
"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.database import init_db
from app.seed import seed_if_empty
from app.templating import render, templates
from app.routers import dashboard, machines, pools, configs, health, tasks, docs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """应用启动钩子：自动建表 + 模拟数据初始化（幂等）"""
    init_db()
    seed_if_empty()
    yield


# 注意：禁用 FastAPI 自带的 Swagger 页面（/docs），该路径保留给「使用文档」模块
app = FastAPI(title="EnvPilot 研发测试环境管理平台", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


class CachedStaticFiles(StaticFiles):
    """静态资源加长缓存头：内网环境每次页面导航不再重复下载 Bootstrap/图标字体（卡顿原因之一）"""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=86400"
        return response


# 静态资源（css / js / 本地化的 bootstrap）
app.mount("/static", CachedStaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

# 注册路由
app.include_router(dashboard.router)
app.include_router(machines.router)
app.include_router(pools.router)
app.include_router(configs.router)
app.include_router(health.router)
app.include_router(tasks.router)
app.include_router(docs.router)


@app.exception_handler(404)
async def page_not_found(request: Request, _exc):
    return templates.TemplateResponse(request, "error.html", {
        "active": "", "code": 404, "message": "页面不存在，请检查访问地址或从左侧导航进入",
    }, status_code=404)


@app.exception_handler(500)
async def server_error(request: Request, _exc):
    return templates.TemplateResponse(request, "error.html", {
        "active": "", "code": 500, "message": "服务内部错误，请查看服务端日志排查",
    }, status_code=500)
