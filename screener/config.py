# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""集中配置。

设计参考了 sngyai/Sequoia-X 的 core/config.py（Pydantic-settings），
但本项目刻意保持零第三方依赖，因此改为普通常量模块。
"""
from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
STATIC_DIR = BASE_DIR / "static"

for _d in (DATA_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- 网络
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://quote.eastmoney.com/",
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
HTTP_TIMEOUT = 12
HTTP_RETRIES = 3
HTTP_BACKOFF = 0.7

# ---------------------------------------------------------------- 缓存 TTL（秒）
SNAPSHOT_TTL = 45
KLINE_TTL = 6 * 3600
INDUSTRY_TTL = 120
INDEX_TTL = 30

# ---------------------------------------------------------------- 东方财富字段
# f1 小数位 f2 最新价 f3 涨跌幅 f4 涨跌额 f5 成交量(手) f6 成交额 f7 振幅
# f8 换手率 f9 市盈率(动) f10 量比 f12 代码 f13 市场 f14 名称 f15 最高 f16 最低
# f17 今开 f18 昨收 f20 总市值 f21 流通市值 f22 涨速 f23 市净率 f24 60日涨跌幅
# f25 年初至今 f62 主力净流入 f100 行业 f115 市盈率(TTM)
SNAPSHOT_FIELDS = (
    "f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f13,f14,f15,f16,f17,f18,"
    "f20,f21,f22,f23,f24,f25,f62,f100,f115"
)

# 沪深 A 股（不含北交所）
FS_ALL_A = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
FS_INDUSTRY = "m:90+t:2"

# 主要指数
INDEX_LIST = [
    ("1.000001", "上证指数"),
    ("0.399001", "深证成指"),
    ("0.399006", "创业板指"),
    ("1.000300", "沪深300"),
    ("0.399905", "中证500"),
    ("1.000688", "科创50"),
]

# ---------------------------------------------------------------- 板块口径
# 【已定稿 2026-11-09】业务决策：选股目标范围确定为「仅主板」，不含原中小板
# 002 / 创业板 30x / 科创板 688/689 / B 股 / 北交所。
# 这是合规与风控口径，**不是收益优化结论**：2026-11-02~11-06 回测显示收窄到
# 主板并未改善超额（T+1 -0.27% vs 全 A -0.16%），详见
# docs/backtest_mainboard_week.html。其余两档口径仅保留用于研究对比，
# 不得作为正式选股范围使用。
# 数据源始终拉全沪深 A 股（大盘概览需要全市场），板块范围只在「选股筛选层」收敛。
# 注意：原中小板 002 已于 2021-04-06 并入深市主板，现行交易所口径属主板；
# 但业务上按旧分类排除，故提供另一档口径用于对比。
BOARD_LABELS = {
    "sh_main": "沪市主板",
    "sz_main": "深市主板",
    "sme": "原中小板(002)",
    "chinext": "创业板",
    "star": "科创板",
    "bse": "北交所",
    "b_share": "B股",
    "other": "其他",
}

BOARD_SCOPES = {
    # 严格主板：沪 600/601/603/605 + 深 000/001/003
    "mainboard_strict": ("sh_main", "sz_main"),
    # 现行交易所主板口径：额外纳入 002
    "mainboard_current": ("sh_main", "sz_main", "sme"),
    # 全 A（恢复旧行为；北交所已在新浪数据源入口剔除）
    "all": ("sh_main", "sz_main", "sme", "chinext", "star"),
}
# 唯一正式选股口径。前端下拉与 /api/strategies 会把其余档位标为「研究对比用」。
BOARD_SCOPE_OFFICIAL = "mainboard_strict"
DEFAULT_BOARD_SCOPE = BOARD_SCOPE_OFFICIAL

BOARD_SCOPE_OPTIONS = [
    {"value": "mainboard_strict", "label": "仅主板（正式口径）· 排除中小板/创业板/科创板",
     "desc": "【正式口径】沪市 600/601/603/605 + 深市 000/001/003；原中小板 002 按旧分类排除",
     "official": True},
    {"value": "mainboard_current", "label": "主板含 002（仅对比，非实盘口径）",
     "desc": "现行交易所口径纳入 002（中小板 2021-04 已并入深市主板）",
     "official": False},
    {"value": "all", "label": "全 A 股（仅对比，非实盘口径）",
     "desc": "恢复全市场口径，含创业板/科创板",
     "official": False},
]

# ---------------------------------------------------------------- 业务参数
# 策略需要 K 线，为避免打爆接口，最多对多少个候选拉 K 线
MAX_KLINE_FETCH = 160
KLINE_WORKERS = 12
KLINE_BARS = 130

# 默认筛选条件（前端可覆盖）
DEFAULT_FILTERS = {
    "min_amount_yi": 1.0,      # 成交额下限（亿元）
    "min_price": 2.0,          # 股价下限，过滤面值退市风险股
    "max_price": 0,            # 0 表示不限
    "pct_min": -9.9,           # 涨跌幅区间
    "pct_max": 9.9,
    "turnover_min": 0.3,       # 换手率下限 %
    "turnover_max": 25.0,
    "pe_min": 0.0,
    "pe_max": 0.0,             # 0 表示不限
    "pb_max": 0.0,             # 0 表示不限
    "mv_min_yi": 30.0,         # 总市值下限（亿元）
    "exclude_st": True,
    "board_scope": DEFAULT_BOARD_SCOPE,   # 选股目标板块范围，见 BOARD_SCOPES
    "exclude_new": True,       # 排除上市不足 60 个交易日的次新（用 K 线长度判断）
    "industry": "",
}
