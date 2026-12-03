"""板块龙头清单 — 人工维护的热门板块与代表个股。

代码/证券简称已对照行情接口核验（2026-11，含更名：300548 博创科技→长芯博创、
300223 北京君正→君正股份）。板块归属为市场惯用口径，部分个股横跨多板块
（如中际旭创同属光模块与 CPO），在各板块按其在该链条中的角色分别收录。
"""
from __future__ import annotations

# 代码前缀 → (上市板, 涨跌幅限制%)
_BOARD_RULES: tuple[tuple[tuple[str, ...], str, int], ...] = (
    (("300", "301", "302"), "创业板", 20),
    (("688", "689"), "科创板", 20),
    (("43", "83", "87", "88", "92"), "北交所", 30),
)


def board_of(code: str) -> dict:
    """按代码前缀识别上市板与涨跌幅限制（主板兜底 10%）。"""
    for prefixes, board, limit in _BOARD_RULES:
        if code.startswith(prefixes):
            return {"board": board, "price_limit": limit}
    return {"board": "主板", "price_limit": 10}


SECTORS: list[dict] = [
    {
        "key": "optical-module",
        "name": "光模块",
        "desc": "AI 算力光互连核心，800G/1.6T 高速光模块放量",
        "stocks": [
            {"code": "300308", "name": "中际旭创", "note": "全球光模块龙头，800G/1.6T 主供"},
            {"code": "300502", "name": "新易盛", "note": "高速光模块头部，LPO 布局领先"},
            {"code": "300394", "name": "天孚通信", "note": "光器件平台龙头（插芯/透镜/光引擎）"},
            {"code": "002281", "name": "光迅科技", "note": "老牌光模块国企，电信+数通"},
            {"code": "000988", "name": "华工科技", "note": "光模块+激光装备"},
            {"code": "603083", "name": "剑桥科技", "note": "800G 光模块与 CPO 交换机"},
            {"code": "688498", "name": "源杰科技", "note": "高速激光器芯片龙头"},
            {"code": "688313", "name": "仕佳光子", "note": "AWG/光芯片与光引擎"},
        ],
    },
    {
        "key": "optical-comm",
        "name": "光通信",
        "desc": "光纤光缆与光通信设备，数通+电信双轮驱动",
        "stocks": [
            {"code": "000063", "name": "中兴通讯", "note": "通信设备龙头"},
            {"code": "600498", "name": "烽火通信", "note": "光通信设备老牌国企"},
            {"code": "601869", "name": "长飞光纤", "note": "光纤光缆龙头"},
            {"code": "600522", "name": "中天科技", "note": "光纤光缆+海缆"},
            {"code": "600487", "name": "亨通光电", "note": "光纤光缆+海缆"},
            {"code": "300570", "name": "太辰光", "note": "光纤连接器/MT 插芯"},
            {"code": "300620", "name": "光库科技", "note": "光纤器件，薄膜铌酸锂调制器"},
            {"code": "688205", "name": "德科立", "note": "光放大器/光传输子系统"},
            {"code": "688195", "name": "腾景科技", "note": "精密光学元件"},
        ],
    },
    {
        "key": "cpo",
        "name": "CPO",
        "desc": "共封装光学：光引擎与交换芯片合封的下一代光互连",
        "stocks": [
            {"code": "300308", "name": "中际旭创", "note": "CPO 与 1.6T 光模块主供"},
            {"code": "300502", "name": "新易盛", "note": "高速光模块，OCS/CPO 布局"},
            {"code": "300394", "name": "天孚通信", "note": "光引擎与 FAU 光纤阵列"},
            {"code": "300570", "name": "太辰光", "note": "MT 插芯/光纤阵列核心供应商"},
            {"code": "688313", "name": "仕佳光子", "note": "AWG 与外置光源"},
            {"code": "300620", "name": "光库科技", "note": "薄膜铌酸锂调制器"},
            {"code": "603083", "name": "剑桥科技", "note": "CPO 交换机整机"},
            {"code": "688498", "name": "源杰科技", "note": "EML/CW 光源芯片"},
            {"code": "300548", "name": "长芯博创", "note": "光模块/光器件（原博创科技）"},
        ],
    },
    {
        "key": "pcb",
        "name": "PCB",
        "desc": "AI 服务器与交换机高多层 PCB / 覆铜板",
        "stocks": [
            {"code": "002463", "name": "沪电股份", "note": "数通高多层 PCB 龙头"},
            {"code": "300476", "name": "胜宏科技", "note": "AI 加速卡 PCB 核心"},
            {"code": "002916", "name": "深南电路", "note": "PCB 龙头国企"},
            {"code": "600183", "name": "生益科技", "note": "覆铜板龙头"},
            {"code": "002938", "name": "鹏鼎控股", "note": "全球 PCB 产值第一（FPC）"},
            {"code": "002384", "name": "东山精密", "note": "FPC+PCB"},
            {"code": "688183", "name": "生益电子", "note": "生益系 PCB，数通占比高"},
            {"code": "603228", "name": "景旺电子", "note": "多品类 PCB"},
            {"code": "002436", "name": "兴森科技", "note": "IC 载板/样板"},
        ],
    },
    {
        "key": "storage",
        "name": "存储芯片",
        "desc": "存储涨价周期：NAND/DRAM 模组、接口与利基存储",
        "stocks": [
            {"code": "603986", "name": "兆易创新", "note": "NOR Flash 龙头，利基存储平台"},
            {"code": "688008", "name": "澜起科技", "note": "内存接口芯片全球龙头"},
            {"code": "301308", "name": "江波龙", "note": "存储模组龙头（嵌入式/企业级）"},
            {"code": "688525", "name": "佰维存储", "note": "存储模组+先进封测"},
            {"code": "001309", "name": "德明利", "note": "存储主控+模组"},
            {"code": "300475", "name": "香农芯创", "note": "企业级存储分销（SK 海力士）"},
            {"code": "300223", "name": "君正股份", "note": "车规存储（原北京君正）"},
            {"code": "688110", "name": "东芯股份", "note": "利基型 NAND/NOR"},
            {"code": "688123", "name": "聚辰股份", "note": "EEPROM/SPD 龙头"},
        ],
    },
    {
        "key": "minor-metals",
        "name": "小金属",
        "desc": "稀土/钨/锡/锑/锗等战略小金属，供给刚性",
        "stocks": [
            {"code": "600111", "name": "北方稀土", "note": "轻稀土龙头"},
            {"code": "300748", "name": "金力永磁", "note": "高性能钕铁硼龙头"},
            {"code": "000831", "name": "中国稀土", "note": "中重稀土平台"},
            {"code": "600549", "name": "厦门钨业", "note": "钨全产业链龙头"},
            {"code": "000657", "name": "中钨高新", "note": "钨硬质合金"},
            {"code": "000960", "name": "锡业股份", "note": "全球锡龙头"},
            {"code": "600301", "name": "华锡有色", "note": "锡/锌/锑多金属"},
            {"code": "002155", "name": "湖南黄金", "note": "金+锑双主业"},
            {"code": "601958", "name": "金钼股份", "note": "钼采选冶龙头"},
            {"code": "603993", "name": "洛阳钼业", "note": "铜钴钼多金属巨头"},
            {"code": "002428", "name": "云南锗业", "note": "锗产业链龙头"},
            {"code": "600456", "name": "宝钛股份", "note": "钛材龙头"},
        ],
    },
    {
        "key": "copper-cable",
        "name": "铜缆高速连接",
        "desc": "数据中心 224G 高速铜缆（DAC/ACC），短距互连性价比方案",
        "stocks": [
            {"code": "002130", "name": "沃尔核材", "note": "高速通信线+线缆材料"},
            {"code": "300563", "name": "神宇股份", "note": "高速平行线"},
            {"code": "300913", "name": "兆龙互连", "note": "数据中心高速线缆"},
            {"code": "600577", "name": "精达股份", "note": "电磁线/高速线材"},
        ],
    },
    {
        "key": "liquid-cooling",
        "name": "液冷服务器",
        "desc": "AI 服务器散热：冷板式/浸没式液冷温控",
        "stocks": [
            {"code": "002837", "name": "英维克", "note": "精密温控/液冷龙头"},
            {"code": "300499", "name": "高澜股份", "note": "液冷板/温控"},
            {"code": "301018", "name": "申菱环境", "note": "数据服务空调与液冷"},
            {"code": "300990", "name": "同飞股份", "note": "工业温控+液冷"},
        ],
    },
    {
        "key": "ai-compute",
        "name": "AI 算力",
        "desc": "AI 服务器整机与国产算力芯片",
        "stocks": [
            {"code": "601138", "name": "工业富联", "note": "AI 服务器全球代工龙头"},
            {"code": "000977", "name": "浪潮信息", "note": "服务器龙头"},
            {"code": "603019", "name": "中科曙光", "note": "国产算力整机"},
            {"code": "000938", "name": "紫光股份", "note": "新华三 ICT 设备"},
            {"code": "688256", "name": "寒武纪", "note": "国产 AI 芯片龙头"},
            {"code": "688041", "name": "海光信息", "note": "国产 CPU/DCU"},
        ],
    },
]


def sectors_with_board() -> list[dict]:
    """对外输出：每只个股附上市板与涨跌幅限制标注。"""
    out = []
    for sec in SECTORS:
        stocks = [{**s, **board_of(s["code"])} for s in sec["stocks"]]
        out.append({**sec, "stocks": stocks})
    return out


def all_codes() -> list[str]:
    """全部去重代码（保持收录顺序，供批量行情分片取数）。"""
    seen: list[str] = []
    for sec in SECTORS:
        for s in sec["stocks"]:
            if s["code"] not in seen:
                seen.append(s["code"])
    return seen
