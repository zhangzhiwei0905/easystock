"""日报路由 — 扫描日报目录提供列表与内容读取。

日报由 ZCode 定时任务生成并 scp 到本目录，后端只做动态扫描，
不做任何写操作；新增文件即时可见，无需重启。列表标题取自当日 journal
的「结论」字段（截断），无 journal 的旧期回退为日期标题。

同一天有两份报告，用 kind 区分：
- close  「A股收盘日报」交易日 15:10 生成，journal 为 {date}.json
- morning「财经早报」每天 09:00 生成，journal 为 {date}-morning.json
同日内 close 排在 morning 前（收盘是当日主报告）。

同日重生成副本（研判经验 A5）：HTML 与 journal 都可能存在
{date}-HHMM-*.html / {date}-HHMM.json 修正副本，视为同一日期、
取后缀数值最大者（无后缀原件视为最旧），列表与 /html 读取一致。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

from config import REPORTS_DIR

router = APIRouter(prefix="/api/reports", tags=["reports"])

# kind -> (文件名正则, journal 文件名正则, 回退标题)。
# dict 顺序即同日内列表排序（close 在前）。
# HTML 正则带可选 -HHMM 组；journal 正则同构（close 的 \d{4} 后缀天然不匹配 -morning）。
_KINDS: dict[str, tuple[re.Pattern, re.Pattern, str]] = {
    "close": (
        re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d{4}))?-A股收盘日报\.html$"),
        re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d{4}))?\.json$"),
        "{date} A股收盘日报",
    ),
    "morning": (
        re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d{4}))?-财经早报\.html$"),
        re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d{4}))?-morning\.json$"),
        "{date} 财经早报",
    ),
}


def _pick_journal(root: Path, date: str, kind: str) -> Path | None:
    """该日 journal（含 -HHMM 副本）取后缀最大者，无匹配返回 None。"""
    jdir = root / "journal"
    pattern = _KINDS[kind][1]
    best: Path | None = None
    best_key = ""
    try:
        names = os.listdir(jdir)
    except OSError:
        return None
    for name in names:
        m = pattern.match(name)
        if not m or m.group(1) != date:
            continue
        p = jdir / name
        if not p.is_file():
            continue
        hhmm = m.group(2) or ""
        if best is None or hhmm > best_key:
            best, best_key = p, hhmm
    return best


def _summary_title(root: Path, date: str, kind: str, limit: int = 46) -> str:
    """从 journal 摘一句话标题；无 journal 回退默认标题。"""
    fallback_tpl = _KINDS[kind][2]
    jp = _pick_journal(root, date, kind)
    if jp is not None:
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
            text = re.sub(r"\s+", " ", str(data.get("结论") or "")).strip()
            if text:
                # 去掉开头的阶段词冒号后仍太长时截断，保留可读性
                return text[:limit] + ("…" if len(text) > limit else "")
        except Exception:
            pass
    return fallback_tpl.format(date=date)


def _list_reports(root: Path) -> list[dict]:
    """扫描目录返回日报元数据（日期倒序，同日 close 在前）。

    同日存在 -HHMM 重生成副本时只保留后缀最大的一份（A5 口径）。
    目录不存在返回空列表。
    """
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out: dict[tuple[str, str], dict] = {}
    for name in names:
        for kind, (pattern, _, _) in _KINDS.items():
            m = pattern.match(name)
            if not m:
                continue
            path = root / name
            if not path.is_file():
                continue
            date, hhmm = m.group(1), m.group(2) or ""
            key = (date, kind)
            prev = out.get(key)
            if prev is not None and prev["_hhmm"] >= hhmm:
                continue
            out[key] = {
                "date": date,
                "kind": kind,
                "title": _summary_title(root, date, kind),
                "size": path.stat().st_size,
                "_hhmm": hhmm,
            }
    reports = [
        {"date": r["date"], "kind": r["kind"], "title": r["title"], "size": r["size"]}
        for r in out.values()
    ]
    # 日期倒序；同日内 close 在前：reverse 排序下取负 rank 保持 kind 升序
    kind_rank = {"close": 0, "morning": 1}
    reports.sort(key=lambda r: (r["date"], -kind_rank[r["kind"]]), reverse=True)
    return reports


@router.get("")
def list_reports():
    return {"reports": _list_reports(REPORTS_DIR)}


@router.get("/{date}/html")
def report_html(date: str, kind: str = "close"):
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
    if kind not in _KINDS:
        raise HTTPException(400, f"kind 应为 {'/'.join(_KINDS)}")
    path: Path | None = None
    pattern = _KINDS[kind][0]
    best_key = ""
    try:
        names = os.listdir(REPORTS_DIR)
    except OSError:
        names = []
    for name in names:
        m = pattern.match(name)
        if not m or m.group(1) != date:
            continue
        p = REPORTS_DIR / name
        if not p.is_file():
            continue
        hhmm = m.group(2) or ""
        if path is None or hhmm > best_key:
            path, best_key = p, hhmm
    if path is None:
        raise HTTPException(404, "当日报告不存在")
    return HTMLResponse(path.read_text(encoding="utf-8"))
