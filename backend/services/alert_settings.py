"""盯盘推送配置（V2）— 单用户单行 JSON，全局一套模板。

存取与校验独立成模块：渲染器（services/alerts.py）只消费 dict，
本模块负责 表 init / defaults 深合并 / 白名单校验。字段可增量演进——
新键靠 DEFAULT_SETTINGS 深合并补齐，DB 里的旧 JSON 不需要迁移。
"""
from __future__ import annotations

import copy
import json
import logging
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from services import db

logger = logging.getLogger(__name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 默认值 = V1 行为逐字节一致（渲染器默认配置单测逐字节断言这层契约）。
# note 段默认关：备注是用户给自己写的暗号，不是每次推送都要看的上下文。
DEFAULT_SETTINGS: dict = {
    "segments": {
        "change_pct": True,   # 现价（+涨跌幅%）
        "next_line": True,    # 距下一线
        "vol_ratio": True,    # 量比
        "seq_of_day": True,   # 今日第N次
        "limit_flag": True,   # 涨跌停标注
        "note": False,        # 规则备注
    },
    "title_style": "compact",  # compact | with_price（标题尾追加 @现价）
    "sound_break": "alarm",    # Bark 音效名；空串 = Bark 默认铃声
    "sound_touch": "",
    "push_cooldown": 60,       # 秒；[0, 600]
    "push_daily_cap": 3,       # 单股单日上限；[1, 10]
    "min_severity": "all",     # all | break_only（触及/上穿类仅落库不推送）
}

TITLE_STYLES = ("compact", "with_price")
MIN_SEVERITIES = ("all", "break_only")

# Bark 官方音效清单（https://bark.day.app）：校验 + 前端下拉共用。
# 未知音效 Bark 静默回落默认铃声，这里直接拦在保存时——配置面板选错
# 不如当场报错。
BARK_SOUNDS = (
    "", "alarm", "anticipate", "bell", "birdsong", "bloom", "calypso",
    "chime", "choo", "descent", "electronic", "fanfare", "glass",
    "gotosleep", "healthnotification", "horn", "ladder", "mailsent",
    "minuet", "multiwayinvitation", "newmail", "newsflash", "noir",
    "paymentsuccess", "shake", "sherwood", "silence", "spell", "suspense",
    "telegraph", "tiptoes", "typewriters", "update",
)

SEGMENT_KEYS = tuple(DEFAULT_SETTINGS["segments"])


class SettingsError(Exception):
    """配置写操作的可预期失败；status_code 供 router 映射 HTTP 状态。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def init_db() -> None:
    with db.get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_settings (
              user_id INTEGER PRIMARY KEY,
              settings_json TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )


def _deep_merge(base: dict, override: dict) -> dict:
    """defaults ← DB 行 深合并（仅 dict 递归；未知键丢弃，防止陈旧键泄漏）。"""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if key not in out:
            continue
        if isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def get_settings(user_id: int = 1) -> dict:
    """用户配置（DB 行深合并 defaults）；无行返回 defaults 深拷贝。

    返回值可被调用方安全改写（渲染器/引擎只读，但测试会篡改）。
    """
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT settings_json FROM alert_settings WHERE user_id=?",
            (user_id,)).fetchone()
    saved = {}
    if row is not None:
        try:
            saved = json.loads(row["settings_json"])
        except ValueError:
            logger.warning("盯盘配置：user %s JSON 损坏，回退默认", user_id)
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
    return _deep_merge(DEFAULT_SETTINGS, saved)


def _validate(partial: dict) -> dict:
    """白名单校验，返回归一化后的合法键值（只含 partial 里出现的键）。"""
    out: dict = {}
    for key, value in partial.items():
        if key == "segments":
            if not isinstance(value, dict):
                raise SettingsError("segments 应为对象")
            segs = {}
            for sk, sv in value.items():
                if sk not in SEGMENT_KEYS:
                    raise SettingsError(f"未知正文段落：{sk}")
                if not isinstance(sv, bool):
                    raise SettingsError(f"段落 {sk} 应为布尔值")
                segs[sk] = sv
            out["segments"] = segs
        elif key == "title_style":
            if value not in TITLE_STYLES:
                raise SettingsError(f"title_style 只能是 {' / '.join(TITLE_STYLES)}")
            out["title_style"] = value
        elif key in ("sound_break", "sound_touch"):
            sound = str(value or "").strip()
            if sound not in BARK_SOUNDS:
                raise SettingsError(f"未知铃声：{sound or '(空)'}")
            out[key] = sound
        elif key == "push_cooldown":
            if not isinstance(value, (int, float)) or isinstance(value, bool) \
                    or not 0 <= value <= 600:
                raise SettingsError("push_cooldown 需在 [0, 600] 秒")
            out["push_cooldown"] = int(value)
        elif key == "push_daily_cap":
            if not isinstance(value, int) or isinstance(value, bool) \
                    or not 1 <= value <= 10:
                raise SettingsError("push_daily_cap 需在 [1, 10] 条")
            out["push_daily_cap"] = value
        elif key == "min_severity":
            if value not in MIN_SEVERITIES:
                raise SettingsError(f"min_severity 只能是 {' / '.join(MIN_SEVERITIES)}")
            out["min_severity"] = value
        else:
            raise SettingsError(f"未知配置项：{key}")
    if not out:
        raise SettingsError("没有可保存的配置项")
    return out


def save_settings(user_id: int, partial: dict) -> dict:
    """部分更新：校验合法键值 → 与现值合并 → 整行覆写，返回保存后的全量配置。

    校验失败抛 SettingsError（不落库）；partial 只含允许键的子集。
    """
    if not isinstance(partial, dict):
        raise SettingsError("配置应为 JSON 对象")
    merged = _deep_merge(get_settings(user_id), _validate(partial))
    init_db()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO alert_settings (user_id, settings_json, updated_at)"
            " VALUES (?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET settings_json=excluded.settings_json,"
            " updated_at=excluded.updated_at",
            (user_id, json.dumps(merged, ensure_ascii=False),
             datetime.now(SHANGHAI).astimezone(timezone.utc).isoformat(timespec="seconds")))
    logger.info("盯盘配置更新：user %s → %s", user_id, merged)
    return merged
