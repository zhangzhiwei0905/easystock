"""FastAPI 入口。"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from config import CORS_ORIGINS, PORTFOLIO_PASSWORD, alerts_monitor_enabled, news_monitor_enabled
from routers import admin as admin_router
from routers import alerts as alerts_router
from routers import auth as auth_router
from routers import chat as chat_router
from routers import discover as discover_router
from routers import fund as fund_router
from routers import groups as groups_router
from routers import knowledge as knowledge_router
from routers import limitup as limitup_router
from routers import news as news_router
from routers import portfolio as portfolio_router
from routers import reports as reports_router
from routers import sector as sector_router
from routers import stock as stock_router
from services import admin as admin_service
from services import alerts as alerts_service
from services import auth as auth_service
from services import fund as fund_service
from services import groups as groups_service
from services import llm_config as llm_config_service
from services import news_push as news_push_service
from services import watch_analysis as watch_analysis_service

app = FastAPI(title="EasyStock API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _attach_request_user(request: Request, call_next):
    """把合法普通用户 token 的 user_id 注入上下文，供 AI 调用日志记录请求归属。"""
    uid = None
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        try:
            uid = auth_service.resolve_token(auth_header[7:].strip())
        except Exception:
            uid = None
    token = llm_config_service.set_request_user_id(uid)
    try:
        return await call_next(request)
    finally:
        llm_config_service.reset_request_user_id(token)


@app.on_event("startup")
async def _startup():
    auth_service.init_all(PORTFOLIO_PASSWORD)
    admin_service.init_db()
    llm_config_service.init_db()
    fund_service.init_db()
    groups_service.init_db()
    watch_analysis_service.init_db()
    alerts_service.init_db()
    news_push_service.init_db()
    # 盯盘引擎常驻任务（async startup 里才有 running loop 可 create_task）
    if alerts_monitor_enabled():
        alerts_service.start_monitor()
    if news_monitor_enabled():
        news_push_service.start_monitor()


@app.on_event("shutdown")
async def _shutdown():
    # cancel 并 await 引擎退出，避免 pending task 警告、进程干净退出
    await alerts_service.stop_monitor()
    await news_push_service.stop_monitor()


@app.get("/api/health")
def health():
    return {"ok": True}


app.include_router(auth_router.router)
app.include_router(chat_router.router)
app.include_router(stock_router.router)
app.include_router(sector_router.router)
app.include_router(discover_router.router)
app.include_router(fund_router.router)
app.include_router(limitup_router.router)
app.include_router(news_router.router)
app.include_router(portfolio_router.router)
app.include_router(groups_router.router)
app.include_router(alerts_router.router)
app.include_router(knowledge_router.router)
app.include_router(reports_router.router)
app.include_router(admin_router.router)
