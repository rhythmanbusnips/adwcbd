# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""A 股选股工作台 —— 历史横截面回测（板块口径对比）。

用法：
    python tools/backtest.py                    # 用缓存跑，缺数据自动补拉
    python tools/backtest.py --refresh         # 强制重拉全部 K 线
    python tools/backtest.py --workers 16

设计要点
--------
* 数据源：东财 push2his 前复权日 K（250 根），含 open/close/volume/amount/turnover/pct。
  腾讯主源虽快，但缺 amount/turnover，无法严格复现「资金异动 / 海龟突破」的成交额门槛。
* 股票池：当前实时快照的全沪深 A 股，按 config.BOARD_SCOPES 分三档口径。
* 前视控制：信号日 T 的横截面只用 kl[:T+1] 重建；60 日涨幅分位也只在当日池内计算。
  未来收益仅用于评估，绝不参与信号生成。
* 可回测策略：5 个价量类策略。低估值优质（value_quality）依赖历史 PE/PB/市值，
  公开日 K 接口不提供，故明确排除，不做近似伪造。
* 已知口径差异：线上量比用东财 f10 交易所口径（盘中折算），历史不可得；
  回测统一回退到 K 线派生量比（当日量 / 前 5 日均量），会低估盘中信号，
  对比结论时应以「同口径横向比较」为准，不要与线上命中数直接对齐。
"""
from __future__ import annotations

import argparse
import html
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from screener import config, datasource as ds, factors, strategies  # noqa: E402

BARS = 250
CACHE_DIR = config.CACHE_DIR / "backtest"
RESULT_PATH = config.CACHE_DIR / "backtest_result.json"
REPORT_PATH = ROOT / "docs" / "backtest_mainboard_week.html"

# 历史无法取得 PE/PB/总市值 -> 低估值优质不参评
ENABLED = [
    "turtle_breakout",
    "ma_bull_volume",
    "pullback_hold",
    "capital_surge",
    "rps_strength",
]
STRATEGY_NAMES = {k: strategies.REGISTRY[k].name for k in ENABLED}
SCOPES = ["mainboard_strict", "mainboard_current", "all"]
SCOPE_NAMES = {
    "mainboard_strict": "仅主板（新口径）",
    "mainboard_current": "主板含002",
    "all": "全A（旧口径）",
}
HORIZONS = [1, 2, 3, 5]


# ---------------------------------------------------------------- 数据层
def latest_trade_date() -> str:
    d = ds._kline_from_eastmoney("600519", 1, 10)
    return d["klines"][-1]["date"]


def cache_path(market: int, code: str) -> Path:
    return CACHE_DIR / f"kline_{market}_{code}.json"


def load_universe() -> list[dict]:
    out = []
    for r in ds.get_snapshot():
        code = str(r.get("code") or "")
        if len(code) != 6 or not code.isdigit():
            continue
        market = int(r.get("market") or 0)
        out.append({
            "code": code,
            "market": market,
            "name": str(r.get("name") or ""),
            "board": factors.board_of(code, market),
        })
    return out


def load_klines(universe: list[dict], as_of: str, refresh: bool = False,
                workers: int = 12) -> dict[str, list[dict]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, list[dict]] = {}
    need = []
    for u in universe:
        p = cache_path(u["market"], u["code"])
        if not refresh and p.exists():
            try:
                kl = json.loads(p.read_text(encoding="utf-8")).get("klines") or []
                if kl and kl[-1]["date"] >= as_of:
                    out[u["code"]] = kl
                    continue
            except (OSError, json.JSONDecodeError):
                pass
        need.append(u)

    def worker(u: dict):
        for attempt in range(3):
            try:
                kl = ds._kline_from_eastmoney(u["code"], u["market"], BARS)["klines"]
                cache_path(u["market"], u["code"]).write_text(
                    json.dumps({"klines": kl}, ensure_ascii=False), encoding="utf-8"
                )
                return u["code"], kl
            except Exception:  # noqa: BLE001
                time.sleep(0.2 * (attempt + 1))
        return u["code"], None

    if need:
        done = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for code, kl in pool.map(worker, need):
                done += 1
                if kl:
                    out[code] = kl
                if done % 500 == 0:
                    print(f"  [拉取] {done}/{len(need)}", flush=True)
    return out


def build_date_index(klines: dict[str, list[dict]]) -> dict[str, dict[str, int]]:
    return {code: {k["date"]: i for i, k in enumerate(kl)}
            for code, kl in klines.items()}


def signal_dates(date_index: dict[str, dict[str, int]]) -> list[str]:
    """取全市场交易日并集里，最新交易日之前的 5 个交易日 = 上一周。"""
    all_dates = sorted({d for m in date_index.values() for d in m})
    return all_dates[-6:-1]


# ---------------------------------------------------------------- 指标层
def metrics_at(kl: list[dict], i: int) -> dict | None:
    """只用 kl[:i+1] 计算 T 日指标（严格无前视）。字段与 factors.kline_metrics 对齐。"""
    if i < 20:
        return None
    sub = kl[: i + 1]
    closes = [k["close"] for k in sub]
    vols = [k["volume"] for k in sub]
    last = sub[-1]

    def ma(n: int) -> float | None:
        return sum(closes[-n:]) / n if len(closes) >= n else None

    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    close20_prev = max(closes[-21:-1]) if len(closes) >= 21 else max(closes[:-1])
    hist5 = vols[-6:-1]
    vol_ratio5 = (round(vols[-1] / (sum(hist5) / 5), 2)
                  if len(hist5) == 5 and sum(hist5) > 0 else None)
    pct_20d = (round((closes[-1] / closes[-21] - 1) * 100, 2)
               if len(closes) >= 21 and closes[-21] > 0 else None)
    pct_60d = (round((closes[-1] / closes[-61] - 1) * 100, 2)
               if len(closes) >= 61 and closes[-61] > 0 else None)
    drawdown3 = (round((closes[-1] / max(closes[-4:]) - 1) * 100, 2)
                 if len(closes) >= 4 and max(closes[-4:]) > 0 else 0.0)
    return {
        "bars": len(sub),
        "last_close": last["close"],
        "close20_prev": round(close20_prev, 2),
        "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
        "vol_ratio5": vol_ratio5,
        "pct_20d": pct_20d, "pct_60d": pct_60d,
        "drawdown3": drawdown3,
        "above_ma20": bool(ma20 and last["close"] > ma20),
        "above_ma60": bool(ma60 and last["close"] > ma60),
    }


def build_row(u: dict, k: dict, m: dict) -> dict:
    """把历史 K 线的一根还原成线上策略可消费的 row。"""
    return {
        "code": u["code"], "market": u["market"], "name": u["name"],
        "board": u["board"],
        "price": k["close"], "open": k["open"], "pct": k["pct"],
        "amount": k["amount"], "amount_est": k["amount"],
        "turnover": k["turnover"], "turnover_est": k["turnover"],
        # 历史无交易所口径量比，显式置 0 强制策略回退到 K 线派生 vol_ratio5
        "vol_ratio": 0,
        # 历史 PE/PB/总市值不可得；value_quality 已排除，此处不伪造
        "pe": 0, "pb": 0, "mv_yi": 0,
    }


def ret_at(kl: list[dict], i: int, h: int) -> float | None:
    j = i + h
    if j >= len(kl):
        return None
    base = kl[i]["close"]
    return kl[j]["close"] / base - 1 if base > 0 else None


# ---------------------------------------------------------------- 回测主循环
def run(refresh: bool = False, workers: int = 12) -> dict:
    t0 = time.time()
    as_of = latest_trade_date()
    print(f"[1/5] 最新交易日: {as_of}", flush=True)

    universe = load_universe()
    print(f"[2/5] 股票池: {len(universe)} 只（全沪深 A 股）", flush=True)

    klines = load_klines(universe, as_of, refresh=refresh, workers=workers)
    print(f"[3/5] K 线可用: {len(klines)} 只，耗时 {time.time()-t0:.0f}s", flush=True)

    date_index = build_date_index(klines)
    dates = signal_dates(date_index)
    print(f"[4/5] 信号日（上一周）: {dates}", flush=True)

    records: list[dict] = []
    for scope in SCOPES:
        allowed = set(config.BOARD_SCOPES[scope])
        pool = [u for u in universe if u["board"] in allowed and u["code"] in klines]
        for date in dates:
            rows, metrics_map, idx_map = [], {}, {}
            for u in pool:
                i = date_index.get(u["code"], {}).get(date)
                if i is None or i < 20:
                    continue
                kl = klines[u["code"]]
                m = metrics_at(kl, i)
                if m is None:
                    continue
                rows.append(build_row(u, kl[i], m))
                metrics_map[u["code"]] = m
                idx_map[u["code"]] = (kl, i)
            if not rows:
                continue

            # 基准：该口径池内全部样本的等权平均收益
            bench: dict[int, float | None] = {}
            for h in HORIZONS:
                vals = [r for kl, i in idx_map.values()
                        if (r := ret_at(kl, i, h)) is not None]
                bench[h] = sum(vals) / len(vals) if vals else None

            hits = strategies.run_strategies(rows, metrics_map, ENABLED)
            by_strategy: dict[str, list[str]] = {}
            for code, sigs in hits.items():
                for s in sigs:
                    by_strategy.setdefault(s["key"], []).append(code)
            all_hit = sorted({c for codes in by_strategy.values() for c in codes})

            groups = [("ALL", all_hit)] + list(by_strategy.items())
            for label, codes in groups:
                for h in HORIZONS:
                    b = bench[h]
                    if b is None:
                        continue
                    rets = [r for c in codes
                            if (kl_i := idx_map.get(c))
                            and (r := ret_at(kl_i[0], kl_i[1], h)) is not None]
                    if not rets:
                        continue
                    avg = sum(rets) / len(rets)
                    records.append({
                        "scope": scope, "date": date, "label": label, "h": h,
                        "n": len(rets), "avg": avg, "bench": b,
                        "excess": avg - b,
                        "win": sum(1 for r in rets if r > 0) / len(rets),
                        "win_vs_bench": sum(1 for r in rets if r > b) / len(rets),
                        "pool": len(rows),
                    })
        print(f"  [回测] {scope} 完成", flush=True)

    result = {
        "meta": {
            "as_of": as_of,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "signal_dates": dates,
            "universe": len(universe),
            "klines": len(klines),
            "enabled": ENABLED,
            "strategy_names": STRATEGY_NAMES,
            "horizons": HORIZONS,
            "scopes": SCOPES,
            "scope_names": SCOPE_NAMES,
            "bars": BARS,
            "source": "东方财富 push2his 日K（前复权 fqt=1），本地缓存 data/cache/backtest/",
            "elapsed_s": round(time.time() - t0, 1),
        },
        "records": records,
    }
    RESULT_PATH.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


# ---------------------------------------------------------------- 聚合
def aggregate(records: list[dict], keys: tuple[str, ...]) -> list[dict]:
    buckets: dict[tuple, list[dict]] = {}
    for r in records:
        buckets.setdefault(tuple(r[k] for k in keys), []).append(r)
    out = []
    for key, group in buckets.items():
        n = sum(x["n"] for x in group)
        wavg = sum(x["avg"] * x["n"] for x in group) / n if n else 0
        wbench = sum(x["bench"] * x["n"] for x in group) / n if n else 0
        out.append({
            **dict(zip(keys, key)),
            # 有效信号日 = 去重后的交易日数。group 内含多个策略标签，
            # 直接用 len(group) 会把「5 日 × 6 组」误算成 30 天。
            "days": len({x["date"] for x in group}),
            "n": n,
            "avg": wavg,
            "bench": wbench,
            "excess": wavg - wbench,
            "win": sum(x["win"] * x["n"] for x in group) / n if n else 0,
            "win_vs_bench": sum(x["win_vs_bench"] * x["n"] for x in group) / n if n else 0,
        })
    return out


# ---------------------------------------------------------------- HTML 报告
def pct(x: float) -> str:
    return f"{x*100:+.2f}%"


def css_class(x: float) -> str:
    return "up" if x > 0 else ("down" if x < 0 else "flat")


def render_html(result: dict) -> str:
    meta, recs = result["meta"], result["records"]
    dates = meta["signal_dates"]

    # 主表 / 逐日表只取「全部信号(去重)」组：ALL 是各策略并集，若与 5 个
    # 策略组一起加权，会把同一批股票重复计入，虚增样本并扭曲均值。
    all_recs = [r for r in recs if r["label"] == "ALL"]
    scope_h = aggregate(all_recs, ("scope", "h"))
    strat = aggregate(recs, ("scope", "label", "h"))
    daily = aggregate(all_recs, ("scope", "date", "h"))

    def get_scope_h(scope, h):
        return next((x for x in scope_h if x["scope"] == scope and x["h"] == h), None)

    # 主表：三口径 × 各持有期
    rows_html = []
    for scope in SCOPES:
        for h in HORIZONS:
            x = get_scope_h(scope, h)
            if not x:
                continue
            rows_html.append(
                f"<tr><td>{SCOPE_NAMES[scope]}</td><td class='num'>T+{h}</td>"
                f"<td class='num'>{x['days']}</td><td class='num'>{x['n']}</td>"
                f"<td class='num {css_class(x['avg'])}'>{pct(x['avg'])}</td>"
                f"<td class='num {css_class(x['bench'])}'>{pct(x['bench'])}</td>"
                f"<td class='num {css_class(x['excess'])}'><b>{pct(x['excess'])}</b></td>"
                f"<td class='num'>{x['win']*100:.1f}%</td>"
                f"<td class='num'>{x['win_vs_bench']*100:.1f}%</td></tr>"
            )

    # 策略分解（新口径）
    strat_html = []
    for label in ["ALL"] + ENABLED:
        name = "全部信号（去重）" if label == "ALL" else STRATEGY_NAMES[label]
        for h in (1, 3):
            x = next((y for y in strat if y["scope"] == "mainboard_strict"
                      and y["label"] == label and y["h"] == h), None)
            if not x:
                continue
            strat_html.append(
                f"<tr><td>{name}</td><td class='num'>T+{h}</td>"
                f"<td class='num'>{x['n']}</td>"
                f"<td class='num {css_class(x['avg'])}'>{pct(x['avg'])}</td>"
                f"<td class='num {css_class(x['excess'])}'><b>{pct(x['excess'])}</b></td>"
                f"<td class='num'>{x['win']*100:.1f}%</td></tr>"
            )

    # 每日明细（T+1）
    daily_html = []
    for date in dates:
        cells = []
        for scope in SCOPES:
            x = next((y for y in daily if y["scope"] == scope
                      and y["date"] == date and y["h"] == 1), None)
            cells.append(f"<td class='num {css_class(x['excess']) if x else ''}'>"
                         f"{pct(x['excess']) if x else '—'}</td>")
        daily_html.append(f"<tr><td>{date}</td>{''.join(cells)}</tr>")

    # SVG：各口径 T+1 超额柱状图（按实际最大绝对值自适应缩放，避免柱子过矮；
    # 数值标签与板块名称分列固定高度，不随柱高错落，也不会贴底被裁切）
    bar_w, bar_gap, base_y, max_h = 90, 40, 140, 100
    vals = [(get_scope_h(s, 1) or {}).get("excess", 0) for s in SCOPES]
    max_abs = max((abs(v) for v in vals), default=0.001) or 0.001
    scale = max_h / max_abs
    bars = []
    for i, (scope, v) in enumerate(zip(SCOPES, vals)):
        hpx = abs(v) * scale
        y = base_y - hpx if v >= 0 else base_y
        color = "#c0392b" if v >= 0 else "#1e8449"
        bx = 70 + i * (bar_w + bar_gap)
        ty = (y - 8) if v >= 0 else (y + hpx + 18)
        bars.append(
            f"<rect x='{bx}' y='{y:.1f}' width='{bar_w}' height='{max(hpx,1):.1f}' "
            f"fill='{color}' rx='3'/>"
            f"<text x='{bx+bar_w/2}' y='{ty:.1f}' text-anchor='middle' "
            f"class='sv' fill='{color}'>{pct(v)}</text>"
            f"<text x='{bx+bar_w/2}' y='{base_y+max_h+42}' text-anchor='middle' "
            f"class='sl'>{SCOPE_NAMES[scope]}</text>"
        )
    svg = (
        "<svg viewBox='0 0 500 310' width='100%' style='max-width:520px'>"
        "<style>.sv{font:12px sans-serif;font-weight:600}"
        ".sl{font:11px sans-serif;fill:#5b6b7c}.ax{stroke:#d5dde6;stroke-width:1}</style>"
        f"<line x1='40' y1='{base_y}' x2='470' y2='{base_y}' class='ax'/>"
        f"<text x='8' y='{base_y+4}' class='sl'>0</text>"
        + "".join(bars) + "</svg>"
    )

    # 核心对比数字
    s1, s3 = get_scope_h("mainboard_strict", 1), get_scope_h("all", 1)
    s1_3 = get_scope_h("mainboard_strict", 3)
    s2_3 = get_scope_h("mainboard_current", 3)
    s3_3 = get_scope_h("all", 3)
    diff = (s1["excess"] - s3["excess"]) if (s1 and s3) else 0
    verdict = ("收窄到主板后超额<strong>改善</strong>" if diff > 0
               else "收窄到主板后超额<strong>走弱</strong>" if diff < 0
               else "收窄到主板后超额<strong>基本持平</strong>")
    # 单日归因：找出拖累最大的信号日，剔除后看其余日子的平均超额
    strict_daily = [y for y in daily if y["scope"] == "mainboard_strict" and y["h"] == 1]
    worst = min(strict_daily, key=lambda y: y["excess"]) if strict_daily else None
    rest = [y["excess"] for y in strict_daily if y is not worst]
    rest_avg = sum(rest) / len(rest) if rest else 0

    # 策略分解关键数字：全部动态取值，避免报告文案硬编码导致重跑后失真
    def st(label, h):
        return next((y for y in strat if y["scope"] == "mainboard_strict"
                     and y["label"] == label and y["h"] == h), None)
    turtle1, turtle3 = st("turtle_breakout", 1), st("turtle_breakout", 3)
    pull1, pull3 = st("pullback_hold", 1), st("pullback_hold", 3)
    ma1, rps1, cap1 = (st(k, 1) for k in
                       ("ma_bull_volume", "rps_strength", "capital_surge"))

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>主板限定选股回测报告 · {dates[0]} ~ {dates[-1]}</title>
<style>
body{{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#243447;
background:#f5f7fa;margin:0;padding:0;line-height:1.65}}
.wrap{{max-width:1080px;margin:0 auto;padding:32px 28px 60px}}
h1{{font-size:26px;margin:0 0 6px;color:#12395f}}
.sub{{color:#6b7c8d;font-size:13px;margin-bottom:26px}}
h2{{font-size:18px;margin:34px 0 12px;padding-left:10px;border-left:4px solid #2563a8;color:#12395f}}
h3{{font-size:14px;margin:20px 0 8px;color:#2c4a68}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:18px 20px;margin:14px 0}}
table{{width:100%;border-collapse:collapse;font-size:12.5px;background:#fff}}
th,td{{padding:8px 10px;border-bottom:1px solid #edf1f5;text-align:left}}
th{{background:#f0f4f9;color:#3c536b;font-weight:600;white-space:nowrap}}
td.num{{text-align:right;font-variant-numeric:tabular-nums}}
tr:hover td{{background:#fafcff}}
.up{{color:#c0392b}} .down{{color:#1e8449}} .flat{{color:#6b7c8d}}
.kpi{{display:flex;gap:14px;flex-wrap:wrap;margin:16px 0}}
.kpi>div{{flex:1;min-width:180px;background:#fff;border:1px solid #e2e8f0;
border-radius:10px;padding:14px 16px}}
.kpi .v{{font-size:22px;font-weight:700;color:#12395f;margin-top:4px}}
.kpi .k{{font-size:11.5px;color:#6b7c8d}}
.note{{background:#fff8e8;border-left:4px solid #e0a800;padding:12px 16px;
font-size:12.5px;border-radius:6px;margin:14px 0}}
.warn{{background:#fdeeee;border-left:4px solid #c0392b;padding:12px 16px;
font-size:12.5px;border-radius:6px;margin:14px 0}}
code{{background:#eef2f7;padding:1px 5px;border-radius:4px;font-size:12px}}
ul{{margin:8px 0 8px 18px;padding:0}} li{{margin:5px 0;font-size:13px}}
.foot{{margin-top:36px;font-size:11.5px;color:#8a98a6;border-top:1px solid #e2e8f0;padding-top:14px}}
</style></head><body><div class="wrap">

<h1>主板限定选股 · 上一周回测报告</h1>
<div class="sub">信号区间 {dates[0]} ~ {dates[-1]}（5 个交易日） · 评估截止 {meta['as_of']}
 · 生成于 {meta['generated_at']} · 数据源：{html.escape(meta['source'])}</div>

<div class="card">
<h2 style="margin-top:0;border:0;padding:0">执行摘要</h2>
<p style="font-size:13.5px;margin:6px 0">
在「仅主板」新口径下，上周 5 个交易日日均产生
<strong>{sum(x['n'] for x in scope_h if x['scope']=='mainboard_strict' and x['h']==1)//5}</strong>
只信号股（T+1 累计 {s1['n'] if s1 else 0} 个「信号-日」观测）。
T+1 等权组合收益 <strong class="{css_class(s1['avg']) if s1 else ''}">{pct(s1['avg']) if s1 else '—'}</strong>，
同期主板池等权基准 <strong class="{css_class(s1['bench']) if s1 else ''}">{pct(s1['bench']) if s1 else '—'}</strong>，
超额 <strong class="{css_class(s1['excess']) if s1 else ''}">{pct(s1['excess']) if s1 else '—'}</strong>。</p>
<p style="font-size:13.5px;margin:10px 0 6px;background:#fdeeee;padding:9px 12px;border-radius:6px">
<strong>更关键的结论：本周为普涨反弹周，5 个价量策略整体跑输基准。</strong>
主板池等权基准 T+3 达 <strong class="{css_class(s1_3['bench']) if s1_3 else ''}">{pct(s1_3['bench']) if s1_3 else '—'}</strong>，
信号组合仅 <strong>{pct(s1_3['avg']) if s1_3 else '—'}</strong>，
超额 <strong class="{css_class(s1_3['excess']) if s1_3 else ''}">{pct(s1_3['excess']) if s1_3 else '—'}</strong>；
且持有越久跑输越多（T+1 {pct(s1['excess']) if s1 else '—'} → T+3 {pct(s1_3['excess']) if s1_3 else '—'}），
符合「突破/动量信号在普涨初期追高、后续动能衰减」的特征。</p>
<p style="font-size:13.5px;margin:6px 0">
板块口径层面：与全 A 旧口径（T+1 超额 {pct(s3['excess']) if s3 else '—'}）相比，{verdict}，
差额 <strong class="{css_class(diff)}">{pct(diff)}</strong>；三档口径 T+3 超额几乎一致
（{pct(s1_3['excess']) if s1_3 else '—'} / {pct(s2_3['excess']) if s2_3 else '—'} / {pct(s3_3['excess']) if s3_3 else '—'}），
<strong>板块范围不是本周效果的主因</strong>。</p>
</div>

<div class="kpi">
<div><div class="k">主板池股票数（新口径）</div><div class="v">
{next((y for y in recs if y['scope']=='mainboard_strict' and y['label']=='ALL' and y['h']==1),{}).get('pool','—')}</div></div>
<div><div class="k">主板 T+1 超额</div><div class="v {css_class(s1['excess']) if s1 else ''}">{pct(s1['excess']) if s1 else '—'}</div></div>
<div><div class="k">全A T+1 超额</div><div class="v {css_class(s3['excess']) if s3 else ''}">{pct(s3['excess']) if s3 else '—'}</div></div>
<div><div class="k">口径差（新-旧）</div><div class="v {css_class(diff)}">{pct(diff)}</div></div>
</div>

<h2>一、回测设计</h2>
<div class="card">
<ul>
<li><strong>数据</strong>：东财 <code>push2his</code> 前复权日 K，每只 {meta['bars']} 根，
覆盖至 {meta['as_of']}。本地缓存 <code>data/cache/backtest/</code>，
本次可用 {meta['klines']} / {meta['universe']} 只。</li>
<li><strong>股票池</strong>：当前实时快照全沪深 A 股 {meta['universe']} 只，
按 <code>config.BOARD_SCOPES</code> 分三档；北交所在数据源入口已剔除。</li>
<li><strong>信号日</strong>：{', '.join(dates)}，即最新交易日之前的 5 个交易日。</li>
<li><strong>前视控制</strong>：T 日横截面只取 <code>kl[:T+1]</code> 重建
（均线、20 日高点、量比、区间涨幅、60 日分位全部只用 T 及之前数据）；
未来价格仅用于计算 T+h 收益，不参与信号生成。</li>
<li><strong>组合</strong>：每个策略当日命中股票等权；「全部信号」为各策略命中去重后的并集。
基准为<strong>该口径池内全部样本</strong>的等权平均收益。</li>
<li><strong>收益</strong>：<code>close[T+h]/close[T]-1</code>，按个股自身交易日序列取第 h 根，
停牌与数据不足自动剔除；不含手续费、滑点与涨跌停不可成交约束。</li>
</ul>
</div>

<div class="warn"><strong>口径与数据局限（必读）</strong>
<ul>
<li><strong>低估值优质策略不参评</strong>：历史 PE / PB / 总市值无法从公开日 K 接口取得，
伪造会污染结论，因此本次只回测 5 个价量类策略（海龟突破、均线多头放量、强势缩量回踩、
资金异动、相对强度 RPS）。线上该策略命中数最多，故本报告<strong>不代表完整工作台的综合收益</strong>。</li>
<li><strong>量比口径差异</strong>：线上用东财 f10 交易所口径（盘中折算），历史不可得；
回测统一用 K 线派生「当日量 / 前 5 日均量」，会低估盘中放量信号。
结论以三档口径<strong>同方法横向对比</strong>为准，不与线上实时命中数直接对齐。</li>
<li><strong>幸存者偏差</strong>：股票池取自当前快照，已退市/长期停牌股不在池内，
结果偏乐观。</li>
<li><strong>单周窗口</strong>：仅 5 个信号日，T+3 只有 3 个有效信号日、T+5 只有 1 个，
样本量小，统计显著性弱；结论只描述这一周，不可外推。</li>
<li><strong>收盘价成交假设</strong>：以 T 日收盘生成信号并按收盘价成交，实盘无法完全复制。</li>
</ul></div>

<h2>二、主结果：三档板块口径 × 持有期（全部信号去重）</h2>
<table><thead><tr><th>板块口径</th><th>持有期</th><th>有效信号日</th><th>信号样本(累计)</th>
<th>组合收益</th><th>池内基准</th><th>超额</th><th>绝对胜率</th><th>跑赢基准率</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
<div class="card"><h3 style="margin-top:0">T+1 超额对比（红涨绿跌）</h3>{svg}</div>
<div class="note">「有效信号日」= 该持有期能取到完整 T+h 收盘价的<strong>去重交易日数</strong>
（T+1 为 5 日、T+2 为 4 日、T+3 为 3 日、T+5 为 1 日）；
「信号样本(累计)」= 各信号日「全部信号(去重)」命中股票数之和，是「信号-日」观测数，
同一股票在不同日会重复计入，并非独立股票数。
T+5 仅 {next((x['days'] for x in scope_h if x['scope']=='mainboard_strict' and x['h']==5),0)} 日可用，
样本过少，<strong>不作为结论依据</strong>。</div>

<h2>三、策略分解（仅主板新口径）</h2>
<table><thead><tr><th>策略</th><th>持有期</th><th>样本数</th><th>组合收益</th><th>超额</th><th>绝对胜率</th></tr></thead>
<tbody>{''.join(strat_html)}</tbody></table>

<h2>四、逐日 T+1 超额明细</h2>
<table><thead><tr><th>信号日</th><th>仅主板（新口径）</th><th>主板含002</th><th>全A（旧口径）</th></tr></thead>
<tbody>{''.join(daily_html)}</tbody></table>

<h2>五、结论与建议</h2>
<div class="card">
<p style="font-size:13.5px"><strong>1. 板块口径：收窄到主板没有带来超额改善。</strong>
仅主板 T+1 超额 <strong class="{css_class(s1['excess']) if s1 else ''}">{pct(s1['excess']) if s1 else '—'}</strong>，
全 A 旧口径 <strong class="{css_class(s3['excess']) if s3 else ''}">{pct(s3['excess']) if s3 else '—'}</strong>，
{verdict} {pct(diff)}；T+3 三档口径分别为
{pct(s1_3['excess']) if s1_3 else '—'} / {pct(s2_3['excess']) if s2_3 else '—'} / {pct(s3_3['excess']) if s3_3 else '—'}，
差异极小。板块范围收窄不改变策略逻辑，仅通过剔除板块的收益贡献与池内 60 日涨幅分位重排产生微弱影响，
<strong>不是本周效果的主因</strong>。</p>

<p style="font-size:13.5px"><strong>2. 真正的问题是策略在普涨周整体跑输等权基准。</strong>
本周主板池等权基准 T+3 为 <strong class="{css_class(s1_3['bench']) if s1_3 else ''}">{pct(s1_3['bench']) if s1_3 else '—'}</strong>，
信号组合 {pct(s1_3['avg']) if s1_3 else '—'}，超额 {pct(s1_3['excess']) if s1_3 else '—'}；
从 T+1（{pct(s1['excess']) if s1 else '—'}）到 T+3 超额持续走负，
符合「突破/动量信号在普涨初期集中命中已拉升个股、后续动能衰减」的特征。</p>

<p style="font-size:13.5px"><strong>3. 单日归因：结论稳健性弱。</strong>
{worst['date'] if worst else '—'} 单日 T+1 超额
<strong class="{css_class(worst['excess']) if worst else ''}">{pct(worst['excess']) if worst else '—'}</strong>，
几乎贡献全周负超额；剔除该日后其余 {len(rest)} 日平均 T+1 超额
<strong class="{css_class(rest_avg)}">{pct(rest_avg)}</strong>（转正）。
仅 5 个信号日，不足以把「跑输」归因为策略长期失效，更可能是单日风格切换所致。</p>

<p style="font-size:13.5px"><strong>4. 策略分解（严格主板口径）：</strong>
海龟突破样本最大（T+1 n={turtle1['n'] if turtle1 else '—'}）且 T+3 超额
<strong class="{css_class(turtle3['excess']) if turtle3 else ''}">{pct(turtle3['excess']) if turtle3 else '—'}</strong>，
是组合主要拖累；均线多头放量 / 相对强度 RPS / 资金异动 的 T+1 超额分别为
{pct(ma1['excess']) if ma1 else '—'} / {pct(rps1['excess']) if rps1 else '—'} / {pct(cap1['excess']) if cap1 else '—'}，均为负。
唯一显著正超额的是<strong>强势缩量回踩</strong>（T+1 {pct(pull1['excess']) if pull1 else '—'}、
T+3 {pct(pull3['excess']) if pull3 else '—'}），但 T+1 仅 {pull1['n'] if pull1 else '—'} 个、
T+3 仅 {pull3['n'] if pull3 else '—'} 个信号-日观测，<strong>样本过小，不可据此调参</strong>。</p>

<p style="font-size:13.5px"><strong>5. 与前次回测的口径差异（勿直接比较）：</strong>
2026-11-05 的抽样回测中「资金异动」曾是唯一持续正超额策略，本次为负。
差异来自三处：(a) 本次用全市场 {meta['klines']} 只而非 488 只抽样；
(b) 历史量比统一用 K 线派生「当日量/前 5 日均量」，线上 f10 交易所口径不可得；
(c) 本周为普涨反弹而非弱市震荡。窗口、股票池与量比口径均不同，两者结论不可互证。</p>

<p style="font-size:13.5px"><strong>6. 下一步建议：</strong>
① 用同一脚本把窗口扩到 8~12 周，覆盖上涨/下跌/震荡多种市况，再判定板块口径优劣；
② 增加按「基准收益正负」的分市况分组，区分「策略失效」与「普涨市天然不利于选股」；
③ 补齐历史 PE/PB/总市值后纳入低估值优质策略，报告才能代表工作台完整收益；
④ 若确要优化，优先收紧海龟突破的追高条件（如加入 3 日回撤或偏离 MA20 上限），
而非继续调整板块范围。</p>
</div>

<div class="foot">本报告由 <code>tools/backtest.py</code> 自动生成 ·
所有数值均来自本地缓存的真实日 K，无估算或填充 ·
明细数据见 <code>data/cache/backtest_result.json</code></div>
</div></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description="A 股选股工作台历史横截面回测")
    ap.add_argument("--refresh", action="store_true", help="强制重拉全部 K 线")
    ap.add_argument("--workers", type=int, default=12, help="并发拉取线程数")
    ap.add_argument("--no-report", action="store_true", help="只跑回测不生成 HTML")
    args = ap.parse_args()

    result = run(refresh=args.refresh, workers=args.workers)
    recs = result["records"]
    print(f"[5/5] 记录 {len(recs)} 条，耗时 {result['meta']['elapsed_s']}s", flush=True)

    print("\n=== 主结果（全部信号去重 · 各口径 T+1 / T+3 超额）===")
    scope_h = aggregate([r for r in recs if r["label"] == "ALL"], ("scope", "h"))
    for scope in SCOPES:
        for h in (1, 3):
            x = next((y for y in scope_h if y["scope"] == scope and y["h"] == h), None)
            if x:
                print(f"  {SCOPE_NAMES[scope]:<14} T+{h}  n={x['n']:<5} "
                      f"收益={pct(x['avg'])} 基准={pct(x['bench'])} "
                      f"超额={pct(x['excess'])} 胜率={x['win']*100:.1f}% "
                      f"有效日={x['days']}")

    if not args.no_report:
        REPORT_PATH.write_text(render_html(result), encoding="utf-8")
        print(f"\n报告已生成: {REPORT_PATH}")


if __name__ == "__main__":
    main()
