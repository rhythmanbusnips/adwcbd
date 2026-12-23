> 📡 **free trading signals — daily picks** · [open →](https://194-242-56-10.sslip.io/m/gh)

# A-Share Smart Stock Screener Workbench

> A zero-dependency local web stock screener: full-market real-time snapshot + multi-factor scoring + 6 technical strategy signals + per-stock candlestick charts.
> **No pip install required** — runs straight on the Python 3.10+ standard library.

[![GitHub](https://img.shields.io/badge/repo-1206673983--cmd/Stock--choser-blue)](https://github.com/1206673983-cmd/Stock-choser)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

## Screenshots

| Overview | Screening Results |
|---|---|
| ![Overview](docs/01-overview.png) | ![Results](docs/02-screening.png) |

| Stock Detail (Candlesticks) | Value Screening |
|---|---|
| ![Detail](docs/03-detail.png) | ![Value](docs/04-value.png) |

---

## 1. See It in Action

```bash
cd astock-screener
python app.py
# 浏览器打开 http://127.0.0.1:8770
```

On startup the full-market snapshot is pre-warmed automatically (about 2 seconds for 5,200+ stocks). Adjust conditions on the left, hit "Start Smart Screening", and results show up in about 0.5 seconds when candlestick data is already cached on disk; a cold start takes 5–10 seconds.

---

## 2. GitHub Research Before Development

Before writing any code, I scanned A-share stock-picking projects with the GitHub API. 44 matched, and by relevance I narrowed them down to these 4 genuine reference points:

| Project | Star | Tech Stack | What I Borrowed | Why I Didn't Follow It |
|---|---|---|---|---|
| **sngyai/Sequoia-X** | 8.3k | Python + baostock + SQLite | **Architecture skeleton**: the `strategy/base.py` strategy abstract base class, decoupling strategies from notifications, Pydantic-style layered config | It's a CLI + Feishu push with no web UI; baostock only provides daily bars, so it can't do intraday real-time |
| **Dzy-HW-XD/a-share-quant-selector** | 468 | Python + akshare + Flask | **Web product form**: categorized strategy results, candlestick visualization, screening UX | akshare is a heavy dependency, and a single strategy (bowl-bottom rebound) isn't general enough |
| **ling-0729/KHunter** | 641 | Python | Directory layout for the full pipeline (data / strategies / timing / risk control / backtesting) | Too heavyweight; running it locally requires a database and a scheduler |
| **ArvinLovegood/go-stock** | 8.0k | Go + desktop app | Productized organization of AI analysis | Go + desktop makes secondary development costly |

**Final choice: borrow Sequoia-X's strategy abstraction skeleton + a-share-quant-selector's web form, and rewrite the data layer myself.**

The key difference is the **data layer** — my research found that every project got stuck on data source stability, so this project builds it into multi-source fault tolerance (see Section 5).

---

## 3. Features

| Module | Description |
|---|---|
| **Market Overview** | Real-time data for 6 major indices, number of advancers/decliners, limit-up/limit-down counts, total turnover of both markets, sector gain leaderboard |
| **Multi-Factor Screening** | Turnover, market cap, change range, turnover-rate range, PE, PB, share price, exclude ST |
| **Smart Scoring** | 6-factor weighting (liquidity 25% / valuation 25% / turnover 15% / momentum 15% / market cap 12% / amplitude 8%), output 0–100 |
| **Strategy Signals** | 6 strategies judged independently; a hit adds at most 25 points and gives a readable reason |
| **Per-Stock Candlesticks** | Click any row to open a drawer: 180 daily candles + MA5/10/20 + volume + zoom |
| **Export** | One-click CSV export (with BOM, so Excel opens it without garbled characters) |

### The 6 Strategies

| Strategy | Type | Core Conditions |
|---|---|---|
| Turtle Breakout | Momentum | Close hits a 20-day high + turnover over 100 million + closes as a bullish candle (to avoid bull traps) |
| Bullish MA Alignment with Volume | Trend | MA5 > MA10 > MA20 + volume ratio ≥ 1.3 + closes up today |
| Strong Pullback on Shrinking Volume | Buy the Dip | 20-day gain > 15% + pullback of 3%–12% + volume shrinks to below 0.9x + holds above MA20 |
| Low Valuation, High Quality | Value | PE 0–20 + PB 0–2.5 + market cap > 10 billion + moderate turnover (snapshot only, no candlesticks needed) |
| Capital Anomaly | Capital Flow | Volume ratio ≥ 2 + gain of 2%–9.5% without hitting limit-up + turnover 2%–15% + turnover value > 300 million |
| Relative Strength RPS | Momentum | 60-day gain in the top 10% of the candidate pool + holds above MA20 + closes up today (O'Neil-style) |

A strategy only needs to inherit `BaseStrategy` and implement `evaluate()`; once registered, it automatically shows up in the frontend.

---

## 4. Directory Structure

```
astock-screener/
├── app.py                   # 入口：零依赖 HTTP 服务 + API 路由
├── screener/
│   ├── config.py            # 配置：TTL、字段映射、默认筛选条件
│   ├── datasource.py        # 数据层：新浪/腾讯/东财三源 + 重试 + 二级缓存
│   ├── factors.py           # 因子计算、筛选、K 线派生指标
│   ├── strategies.py        # BaseStrategy + 6 个策略实现
│   ├── scoring.py           # 复合打分模型
│   └── service.py           # 编排：快照→筛选→K线池→策略→打分→排序
├── static/
│   ├── index.html
│   ├── style.css
│   ├── app.js
│   └── vendor/echarts.min.js   # 本地内置，不依赖 CDN
└── data/cache/              # K 线磁盘缓存（6 小时 TTL）
```

The layering principle matches Sequoia-X: **the data layer doesn't know strategies exist, and the strategy layer doesn't know where the data comes from.**

---

## 5. The Data Layer: Why It's Designed This Way

What the three free APIs actually behave like, measured (2026-10):

| Data Source | Purpose | Measured Problem | Countermeasure |
|---|---|---|---|
| **Sina** Market_Center | Full-market snapshot (primary) | Hard cap of 100 rows per page; under 8-way concurrency it occasionally returns `null` | Use the count API to determine page count, treat `null` as a failure and retry, and backfill failed pages serially for two rounds |
| **Tencent** ifzq | Daily candles (primary) | No turnover/turnover-rate fields | Used only to compute moving averages and volume ratio; turnover still comes from the snapshot |
| **Eastmoney** push2 | Sectors, indices, fallback | 100 rows cap per page; **deep paging and burst concurrency get connections cut** | Demoted to a backup source, enabled only when the primary fails |

Four layers of fault tolerance:

1. **Request level**: exponential backoff retries (0.8s → 1.6s → 3.2s, with jitter)
2. **Pagination level**: 8 concurrent pages + failed pages backfilled serially for two rounds
3. **Source level**: Sina fails → switch to Eastmoney; Tencent candles fail → switch to Eastmoney
4. **Cache level**: `stale-while-error` — even if everything goes down, return the last successful data with a `stale` flag; the frontend badge turns yellow instead of showing a blank error page

Measured performance: a full-market snapshot of 5,222 stocks in **2 seconds**; candles at 25 stocks/second (cold) and near 0 once cached; one complete screening run takes 0.5–5 seconds.

---

## 6. API
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 探活 + 快照年龄 |
| GET | `/api/overview` | 指数、涨跌家数、成交额、板块榜 |
| GET | `/api/strategies` | 策略元数据 + 默认筛选条件 |
| POST | `/api/screen` | 执行选股（body 见下） |
| GET | `/api/kline?code=600519&market=1&bars=180` | 个股 K 线 + 指标 |

```jsonc
// POST /api/screen
{
  "filters": { "min_amount_yi": 1, "pct_min": -9.9, "pe_max": 0, "exclude_st": true },
  "strategies": ["turtle_breakout", "rps_strength"],   // 省略 = 全开
  "top_n": 50
}
```

返回里每行都带 `score`（总分）/ `base_score`（基准分）/ `signal_score`（信号分）/
`components`（因子拆解）/ `signals`（命中策略与理由），前端据此渲染，不做二次计算。

---

## 七、打分模型

```
总分 = 基准分 × 75% + 策略信号分 × 25%

基准分（横向分位归一）
  流动性（成交额分位）   25%
  估值（PE/PB 越低越好）  25%
  换手活跃（3%~10% 最优） 15%
  动量（今日涨幅分位）    15%
  市值适中（50~800 亿）   12%
  振幅（2%~8% 最优）       8%
```

刻意让基准分占大头：**没有命中任何策略的票也能凭基本面拿到合理分数**，
避免「没进 K 线候选池就必然垫底」的偏差。命中策略则在此之上最多加 25 分。

---

## 八、板块口径（选股目标范围）

> **已定稿（2026-11-09）**：选股目标范围确定为 **仅主板**，不含原中小板 002、
> 创业板 30x、科创板 688/689、B 股与北交所。这是**合规与风控口径，不是收益优化结论**——
> 上一周回测（`docs/backtest_mainboard_week.html`）显示收窄到主板并未改善超额
> （T+1 -0.27% vs 全 A -0.16%，T+3 三档口径几乎一致）。

数据源始终拉取全沪深 A 股（大盘概览需要全市场），**板块范围只在选股筛选层收敛**，
因此首屏指数、涨跌家数、板块热度仍是全市场全景，只有选股池受板块口径约束。

| 口径 | 用途 | 纳入板块 | 证券代码 |
|---|---|---|---|
| `mainboard_strict` | **正式（默认）** | 沪市主板 + 深市主板 | 600/601/603/605、000/001/003 |
| `mainboard_current` | 研究对比 | 现行交易所主板口径 | 上述 + 002 |
| `all` | 研究对比 | 全 A 股 | 上述 + 30x 创业板、688/689 科创板 |

正式口径默认排除：创业板 30x（300/301/302…）、科创板 688/689、原中小板 002、
B 股 200/900、北交所。北交所已在新浪数据源入口按 `bj` 前缀剔除，东财 `fs` 也不含北交所。

> **口径提示**：原中小板（002）已于 2021-04-06 并入深市主板，现行交易所官方分类里
> 002 属主板。本项目按业务旧分类排除；如需按现行口径做对照研究，可把 `board_scope`
> 切成 `mainboard_current`（`POST /api/screen` 的 `filters.board_scope`，或前端下拉框），
> 但**该档仅用于研究对比，不作为正式选股范围**。

前端「板块范围」下拉默认锁定 `mainboard_strict`；切到其余档位时，下拉说明、结果行
与提示会明确标注「对比口径·非实盘」。`meta` 返回 `board_scope` / `board_official` /
`board_eligible` / `board_excluded` / `board_breakdown`，`metaLine` 会显示「主板 N 只」。

---

## 九、局限与免责

- **不构成投资建议。** 所有信号是基于历史价量的统计特征，不预测未来。
- **K 线候选池上限 160 只**（`config.MAX_KLINE_FETCH`）。策略只在这 160 只里跑，
  按成交额降序取。想要更大覆盖就把这个值调大（代价是首次要等更久）。
- 快照缺**行业字段**（新浪不提供、东财接口不稳），所以没做按行业筛选，只保留板块热度榜。
- 分钟级数据、龙虎榜、资金流向明细均未接入。
- 数据来自公开免费接口，**仅供个人研究**，请控制请求频率。

---

## 十、Roadmap

- [ ] 行业映射表（本地持久化东财 f100，一次构建长期复用）
- [x] 回测：历史横截面超额与胜率（`tools/backtest.py` → `docs/backtest_mainboard_week.html`）
- [ ] 回测：最大回撤 / 分市况评估 / 窗口扩到 8~12 周
- [ ] 自选股监控 + 定时选股（收盘后自动跑，推送到飞书/企微）
- [ ] 北交所支持（当前口径与东财 `fs` 保持一致，剔除 bj）

---

## 十一、开源许可

本项目采用 **Apache License 2.0** 开源，许可全文见根目录 [`LICENSE`](LICENSE)，
归属声明见 [`NOTICE`](NOTICE)。

- 在保留版权、许可、NOTICE 与修改说明的前提下，可自由使用、复制、修改、分发、
  再许可及商业使用；**第 3 条额外提供明确的专利授权**。
- 分发衍生版本须：随附许可全文、对修改过的文件加醒目说明、保留原作的版权/专利/
  商标/归属声明（第 4 条）。本许可**不授予商标使用权**（第 6 条）。
- 软件按「原样」提供，不附带担保，并含责任限制条款（第 7、8 条）。
- 本项目**不构成投资建议**，另见「九、局限与免责」。

**第三方组件与数据边界（重要）**

| 内容 | 许可 / 归属 | 说明 |
|---|---|---|
| 项目自身源代码（Python / HTML / CSS / JS） | Apache-2.0 · Copyright 2026 1206673983-cmd | 见 `LICENSE` / `NOTICE` |
| `static/vendor/echarts.min.js` | Apache-2.0 · The Apache Software Foundation | 与项目**同许可但不同版权人**；原文件许可头保留，声明见 `static/vendor/NOTICE.md` |
| 新浪 / 腾讯 / 东方财富行情数据 | 各数据源服务条款 | Apache-2.0 许可**不授予**对上游数据接口的使用权 |

> **许可变更说明**：本仓库早期提交曾附带 MIT 许可，当前版本已切换为 Apache-2.0。
> 请以当前根目录 `LICENSE` 为准；如需使用历史版本，请查阅对应提交中的许可文件。
> 若用于公开分发或商业场景，请先确认上游数据源条款，并按 Apache-2.0 第 4 条
> 保留 ECharts 的版权与许可声明。


---

### 📡 Follow

free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh
