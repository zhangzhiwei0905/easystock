"""生产同源入口：挂载 frontend/dist 静态资源并做 SPA 路由兜底（/api/* 保持 404 JSON）。"""
from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from main import app

DIST_DIR = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()
ASSETS_DIR = DIST_DIR / "assets"

if ASSETS_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="frontend-assets")


@app.get("/{full_path:path}", include_in_schema=False)
def _spa_fallback(full_path: str):
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")

    if full_path and DIST_DIR.is_dir():
        candidate = (DIST_DIR / full_path).resolve()
        if candidate.is_file() and DIST_DIR in candidate.parents:
            return FileResponse(candidate)

    index_file = DIST_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    raise HTTPException(status_code=404, detail="Frontend bundle not built")
