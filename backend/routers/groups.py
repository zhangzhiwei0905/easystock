"""自定义分组路由 — 用户隔离的分组 CRUD + 组内实时行情。需登录后访问。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from services import astock
from services import groups as gp
from routers.auth import current_user

router = APIRouter(prefix="/api/groups", tags=["groups"])


class GroupNameReq(BaseModel):
    name: str


class AddStockReq(BaseModel):
    code: str


@router.get("")
def list_groups_route(uid: int = Depends(current_user)):
    return {"groups": gp.list_groups(uid)}


@router.post("")
def create_group_route(req: GroupNameReq, uid: int = Depends(current_user)):
    try:
        gid = gp.create_group(uid, req.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "id": gid}


@router.put("/{gid}")
def rename_group_route(gid: int, req: GroupNameReq, uid: int = Depends(current_user)):
    try:
        gp.rename_group(uid, gid, req.name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/{gid}")
def delete_group_route(gid: int, uid: int = Depends(current_user)):
    try:
        gp.delete_group(uid, gid)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/membership/{code}")
def group_membership_route(code: str, uid: int = Depends(current_user)):
    code = astock.normalize_code(code)
    return {"group_ids": gp.membership(uid, code)}


@router.get("/{gid}/quotes")
def group_quotes_route(gid: int, uid: int = Depends(current_user)):
    try:
        stocks = gp.list_stocks(uid, gid)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not stocks:
        return {"rows": []}
    codes = [s["code"] for s in stocks]
    q = astock.tencent_quote(codes)
    rows = []
    for s in stocks:
        info = q.get(s["code"], {})
        rows.append({
            "code": s["code"],
            "name": info.get("name") or s.get("name") or s["code"],
            "price": info.get("price", 0) or 0,
            "last_close": info.get("last_close", 0) or 0,
            "change_pct": info.get("change_pct", 0) or 0,
        })
    return {"rows": rows}


@router.post("/{gid}/stocks")
def add_stock_route(gid: int, req: AddStockReq, uid: int = Depends(current_user)):
    code = astock.normalize_code(req.code)
    quote = astock.tencent_quote([code]).get(code, {})
    name = quote.get("name", "")
    try:
        gp.add_stock(uid, gid, code, name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/{gid}/stocks/{code}")
def remove_stock_route(gid: int, code: str, uid: int = Depends(current_user)):
    code = astock.normalize_code(code)
    try:
        gp.remove_stock(uid, gid, code)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}
