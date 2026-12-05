# Multi-Asset Risk Agent

一个证据优先、可解释、可本地运行的数字资产交易风险分析 Agent。

系统根据交易所、方向、金额、成本上限和链上需求获取公开数据，使用确定性公式评估交易风险。它支持单笔评估和多交易对比较，并在看板中展示风险贡献度、市场状态和历史基线。中文摘要可由本地 DeepSeek 生成，也可使用规则模板。

> 本项目不预测价格涨跌、不自动下单，也不构成投资建议。结论只适用于报告生成时点、指定交易所、交易对、方向和金额。

## 1. 主要功能

- 获取实时订单簿、5分钟K线、跨交易所价格和BTC链上数据
- 模拟指定金额逐档吃单，计算VWAP、价差、冲击和综合成本
- 计算1小时/24小时实现波动率和最大回撤
- 校验已收盘 K 线的完整性、订单簿新鲜度和跨交易所报价时序，并用 `PASS / DEGRADED / FAIL` 标记数据质量
- 用同交易所、同交易对的历史波动率计算百分位及 z-score，默认最多取 180 个有效日
- 输出成交、波动、链上结算、数据证据四类风险，默认比较 10 个交易对并拆解 0～100 分的风险贡献度
- 识别正常、闪崩、执行流动性不足和未知状态，展示原始基线及闪崩时可用的 EWMA 基线
- 输出 JSON、Markdown 和独立 HTML 看板，看板顶部展示市场风险摘要

市场状态规则、历史回放与 EWMA 参数敏感性见 [市场状态模块文档](README_MARKET_REGIME.md)。

支持的USD交易对：

```text
BTC-USD   ETH-USD   SOL-USD   XRP-USD   ADA-USD
DOGE-USD  LTC-USD   LINK-USD  AVAX-USD  DOT-USD
```

## 2. 系统架构

```text
用户交易计划
    │
    ├── Kraken / Coinbase订单簿与K线
    ├── 另一交易所中间价校验
    ├── mempool.space / Blockstream链上数据
    └── 本地Kraken历史波动数据库
            │
            ▼
      数据质量闸门
      PASS / DEGRADED / FAIL
            │
            ▼
      确定性风险计算引擎
      ├── 成交成本风险
      ├── 市场波动风险
      ├── 链上结算风险
      └── 数据与证据风险
            │
            ▼
      评分、排名与风险贡献度
      市场状态识别与历史基线对照
            │
            ▼
      本地 DeepSeek 或规则摘要
            │
            ▼
      JSON + Markdown + HTML报告
```

核心原则：**程序负责事实和计算，LLM负责表达和组织。**

风险等级、指标、阈值和排名均由普通程序计算，LLM不能修改这些结果。

## 3. 免费数据源

所有核心数据源均为公开免费接口，不要求付费API Key。

| 用途 | 数据源 | 接口或方式 | 回退策略 |
|---|---|---|---|
| Kraken订单簿（默认） | Kraken REST | `/0/public/Depth?pair=...&count=1000` | 无 |
| Kraken订单簿（可选） | Kraken WebSocket v2 | `wss://ws.kraken.com/v2`，1000档book快照 | Kraken REST Depth |
| Kraken K线 | Kraken REST | `/0/public/OHLC?pair=...&interval=5` | 无 |
| Coinbase订单簿 | Coinbase Exchange REST | `/products/{pair}/book?level=2` | Kraken/Gemini校验 |
| Coinbase K线 | Coinbase Exchange REST | `/products/{pair}/candles?granularity=300` | 无 |
| 跨源价格验证 | Coinbase、Kraken、Gemini | 获取另一市场中间价 | 按可用顺序切换 |
| BTC Mempool | mempool.space | `/api/mempool` | Blockstream |
| BTC建议费率 | mempool.space | `/api/v1/fees/recommended` | Blockstream |
| BTC预计区块 | mempool.space | `/api/v1/fees/mempool-blocks` | Blockstream |
| BTC近期区块 | mempool.space | `/api/v1/blocks` | Blockstream `/blocks` |
| 历史波动基线 | Kraken免费OHLCVT季度ZIP | 5分钟OHLCVT | 本地持续积累 |

每次评估时，市场、跨源和链上数据会并行获取。Kraken默认使用REST，设置 `USE_KRAKEN_WEBSOCKET=true` 后优先使用WebSocket，失败时自动切换REST；mempool.space失败时切换Blockstream。如果订单簿快照接近2秒上限，程序会在计算成交成本前重新获取。

## 4. 用户输入

| 字段 | 含义 | 示例 |
|---|---|---|
| `pair` | 交易对 | `BTC-USD` |
| `side` | 买入或卖出 | `buy` |
| `amount` | 金额或基础资产数量 | `10000` |
| `amount_unit` | 金额单位 | `USD` |
| `venue` | 交易场所 | `kraken` |
| `order_type` | 市价单或限价单 | `market` |
| `limit_price` | 限价单价格 | `60000` |
| `max_total_cost_pct` | 最大可接受综合成本 | `0.8` |
| `trading_fee_pct` | 用户实际手续费率 | `0.4` |
| `involves_onchain_transfer` | 是否涉及链上转账 | `false` |
| `expected_confirmation_minutes` | 期望确认时间 | `30` |
| `risk_preference` | 风险偏好 | `balanced` |

如果省略`trading_fee_pct`，程序使用保守估算并在报告中标记：Coinbase 0.60%，Kraken 0.80%。这些默认值不是用户实时费率，正式使用时应输入账户实际档位。

## 5. 四类风险的计算方法

### 5.1 成交成本风险

设最优买价为`best_bid`，最优卖价为`best_ask`：

```text
mid = (best_bid + best_ask) / 2
target_quantity = amount_usd / mid
```

买入时从最低卖价开始逐档吃单，卖出时从最高买价开始逐档吃单：

```text
VWAP = Σ(price_i × filled_quantity_i) / Σ(filled_quantity_i)
```

买卖价差及半边价差成本：

```text
spread_pct = (best_ask - best_bid) / mid × 100
spread_cost_pct = spread_pct / 2
```

订单簿冲击：

```text
book_impact_pct = |VWAP - best_executable_price| / mid × 100
```

综合成本：

```text
total_cost_pct = spread_cost_pct
               + book_impact_pct
               + trading_fee_pct
```

链上手续费和提现费不会混入交易所成交成本。

订单簿覆盖倍数：

```text
coverage_ratio = visible_executable_quantity / target_quantity
```

初始要求为`coverage_ratio ≥ 1.20`。程序只使用可见档位，不外推不可见流动性。

评级规则：

- 可见订单簿不能完整覆盖目标金额：高
- 综合成本超过用户上限：高
- 综合成本达到上限的75%以上：中
- 综合成本低于上限的75%：低

### 5.2 市场波动风险

使用5分钟收盘价计算对数收益率：

```text
r_t = ln(close_t / close_(t-1))
```

非年化实现波动率：

```text
RV = sqrt(Σ(r_t²)) × 100
```

1 小时实现波动率需要 13 个连续收盘价，24 小时实现波动率需要 289 个连续收盘价（288 段收益）。系统按评估时点固定窗口，只纳入已收盘的 5 分钟 K 线。遇到缺口、重复时间戳或无效收盘价时，对应指标标记为不可用并附原因。报告还提供 24 小时和可用长窗口的最大回撤。

```text
running_peak_t = max(close_1 ... close_t)
drawdown_t = (close_t - running_peak_t) / running_peak_t × 100
max_drawdown = |min(drawdown_t)|
```

历史百分位使用同一交易所、交易对和5分钟频率下最近180个历史日样本：

```text
percentile = count(history_value ≤ current_RV_24h) / N × 100
```

| 历史分位 | 风险等级 |
|---|---|
| `P90及以上` | 高 |
| `P75至P90` | 中 |
| `P75以下` | 低 |
| 样本少于30天 | 无法判断 |

历史分位只说明当前波动相对于自身历史是否异常，不预测价格方向。

波动率 z-score 使用和历史分位相同的有效波动样本。成交量 z-score 对 `log(1 + volume_24h)` 计算，当前成交量来自完整 24 小时内 288 根已收盘的 5 分钟 K 线。两项 z-score 用于解释历史异常，历史分位仍用于评级和综合评分。

### 5.3 BTC链上结算风险

只有用户声明涉及链上充值、提现或转账时，链上风险才参与评级。

主要指标包括Mempool交易数、总vBytes、建议费率、预计区块和近期出块间隔。

```text
estimated_backlog_blocks = mempool_vbytes / 1,000,000
```

| 积压区块数 | 风险等级 |
|---|---|
| `>5` | 高 |
| `2至5` | 中 |
| `≤2` | 低 |

系统可以根据期望确认时间选择对应建议费率，但只表达概率或区块区间，不承诺固定分钟数。

目前只有BTC链上适配器。ETH、SOL等不会错误套用BTC Mempool数据；要求这些资产的链上评级时，系统返回`unknown`并说明需要原生链数据。

### 5.4 数据与证据风险

数据质量是前置闸门，不是普通附加分。

| 检查项 | 初始阈值 |
|---|---|
| 订单簿年龄 | `≤2秒` PASS；`2～10秒` DEGRADED；`>10秒` FAIL |
| 订单簿覆盖 | `≥1.20倍` PASS；`1～1.20倍` DEGRADED；`<1倍` FAIL |
| K线年龄 | `≤1个周期` PASS；`≤2个周期` DEGRADED；否则FAIL |
| 跨源报价时序 | 两份报价各自年龄 ≤5 秒且时间差 ≤2 秒时才比较中间价。报价缺失、过期或不同步时，跨源校验为 `DEGRADED` |
| 跨源中间价偏差 | ≤0.5% 为 `PASS`，大于 0.5% 且 ≤1.5% 为 `DEGRADED`，超过 1.5% 为 `FAIL` |
| 历史基线 | 至少30天，否则DEGRADED |
| 链上数据年龄 | 涉及链上交易时要求`≤60秒` |

| 闸门 | 行为 |
|---|---|
| `PASS` | 正常输出评级 |
| `DEGRADED` | 可以判断，但降低置信度 |
| `FAIL` | 禁止输出低风险；核心数据失败时停止完整评级 |

基础置信度为98%。每个`DEGRADED`检查扣12个百分点，每个`FAIL`检查扣35个百分点，最低为0%。

## 6. 总体风险规则

1. 数据闸门为`FAIL`：总体为`unknown`
2. 任一可执行风险为`high`：总体为`high`
3. 任一风险为`medium / unknown`，或闸门为`DEGRADED`：总体为`medium`
4. 其他情况：总体为`low`

高风险项目不会被其他低风险项目平均掉。

## 7. 多交易对分数与排名

默认不涉及链上转账时：

```text
comparison_score = 45% × execution_score
                 + 40% × volatility_score
                 + 15% × evidence_score
```

成交分数：

```text
cost_ratio = total_cost_pct / max_total_cost_pct

cost_ratio ≤ 1:
execution_score = min(100, 80 × cost_ratio)

cost_ratio > 1:
execution_score = min(100, 85 + 60 × (cost_ratio - 1))
```

订单簿无法覆盖目标金额，或成交成本、覆盖率缺失时，计算采用 100 分作为该项的保守分值。

波动分数：

```text
volatility_score = historical_percentile
```

历史分位不可用时按80分保守处理。

证据分数：

```text
gate_floor = PASS:10, DEGRADED:60, FAIL:100
evidence_score = max(gate_floor, (1 - confidence) × 100)
```

涉及链上转账时，权重改为：

```text
成交35% + 波动30% + 链上20% + 证据15%
```

链上等级映射：`low=25, medium=60, high=90, unknown=80`。

每项贡献点数由分项得分乘以权重得到，显示到小数点后两位，各项相加等于综合分数。看板里的 **查看计算明细** 展示分项得分、权重、贡献点数和使用保守分值的原因。

数据闸门为 `FAIL` 或总体等级为 `unknown` 的交易对会标记为弱证据，并从排名和最高、最低风险摘要中排除。市场状态看板保留该行并显示分数不可用。批量 API 通过 `rank: null` 标记这一情况，仍返回 `risk_score` 和 `score_breakdown` 供诊断。

市场状态先用原始基线判断。识别为闪崩且历史数据通过校验时，看板会同时展示默认半衰期为 30 天的 EWMA 基线。综合风险分数的波动项使用原始历史百分位。

分数只用于同一批次、同场所、同方向、同金额和同一时点的横向比较。

## 8. Agent做什么，LLM做什么

### Agent负责

1. 校验输入
2. 并行调用免费数据源
3. 执行数据源回退
4. 检查数据年龄、覆盖、缺失和跨源偏差
5. 使用固定公式计算四类风险
6. 读取历史数据库并计算历史分位
7. 计算多交易对分数与排名
8. 组织结构化证据
9. 调用本地LLM
10. 输出JSON、Markdown和可视化报告

### LLM负责

项目使用本地`DeepSeek-R1-Distill-Qwen-1.5B`。LLM只负责：

- 生成自然中文执行摘要
- 概括多交易对风险分布
- 对程序已批准的建议排序
- 解释结论边界

LLM不能：

- 修改风险等级、分数或排名
- 修改程序计算的指标
- 新增未经批准的操作建议
- 预测价格涨跌
- 承诺链上确认时间
- 在证据不足时输出低风险

程序使用Pydantic JSON Schema验证输出。若Ollama不可用、超时或JSON不合法，系统自动使用确定性模板，风险计算不会中断。

## 9. 本地DeepSeek与Ollama

本地摘要可连接 Ollama。使用仓库自带的 Bash 脚本时，需先准备 `tools/ollama/ollama` 和 `models/deepseek-r1-1.5b/DeepSeek-R1-Distill-Qwen-1.5B-Q4_K_M.gguf`。也可以通过 `LLM_BASE_URL` 和 `LLM_MODEL` 指定已运行的 Ollama 服务与模型。

```text
Ollama版本: 0.40.16
模型:       deepseek-r1:1.5b-local
量化:       Q4_K_M GGUF
大小:       约1.1 GB
推理:       本地CPU
云端:       OLLAMA_NO_CLOUD=true
地址:       http://127.0.0.1:11434
```

```bash
bash scripts/start_local_llm.sh
```

另开一个终端，在仓库根目录注册模型并检查服务。

```bash
bash scripts/create_local_deepseek.sh
bash scripts/check_local_llm.sh
```

启用模型摘要时，在运行 API 或生成看板的终端将 `LLM_PROVIDER` 设为 `ollama`。

## 10. 安装与运行

以下命令从仓库根目录运行，建议使用 Python 3.12。`LLM_PROVIDER=off` 会启用规则摘要，本地模型配置见上一节。

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,history]"
export LLM_PROVIDER=off
```

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,history]"
$env:LLM_PROVIDER = 'off'
```

在当前终端运行以下命令启动 API。PowerShell 中，后续命令里的 `python` 均可换成 `.\.venv\Scripts\python.exe` 来使用虚拟环境。

```bash
python -m uvicorn btc_risk_agent.main:app --reload
```

- [交互式 API 文档](http://127.0.0.1:8000/docs)
- [服务健康检查](http://127.0.0.1:8000/health)
- [行情数据源检查](http://127.0.0.1:8000/health/data-sources)
- [LLM 服务检查](http://127.0.0.1:8000/health/llm)

## 11. 准备历史基线

```bash
python -m scripts.prepare_multi_asset_history --quarters 2026Q2 2026Q3
```

从仓库根目录运行。脚本通过 HTTP Range 读取 Kraken 季度 ZIP 中的 5 分钟文件，将每日实现波动率和成交量写入 `HISTORY_DB_PATH`（默认 `data/risk_history.db`）。导入后按第 14 节生成看板。季度参数可按可用归档调整。EWMA 还会检查有效样本量、历史新鲜度和日期间断。

每个历史样本覆盖一个完整的 UTC 日，和实时窗口使用相同的 288 个 5 分钟收益率。对于官方归档省略的无成交区间，只有起止锚点均有实际观测、日内至少 95% 的 K 线存在时，脚本才沿用前一个收盘价并记 0 成交量。手工 CSV 导入使用严格连续窗口，遇到未知缺口就跳过受影响的日期。历史查询最多取最近 180 个有效日期，达到 30 个有效日期可计算分位，日期允许间断。

旧导入器写入的季度归档记录需要重新从原始 5 分钟 K 线导入。历史基线按交易所、交易对和采样频率匹配。首次运行实时报告时，本地数据库可能只有当天观测，历史查询从以前的日期取样。

## 12. API示例

### 单笔评估

```bash
curl -X POST http://127.0.0.1:8000/risk-assessments \
  -H 'Content-Type: application/json' \
  -d '{
    "pair": "BTC-USD",
    "side": "buy",
    "amount": 10000,
    "amount_unit": "USD",
    "venue": "kraken",
    "order_type": "market",
    "max_total_cost_pct": 0.8,
    "trading_fee_pct": 0.4,
    "involves_onchain_transfer": true,
    "expected_confirmation_minutes": 30,
    "risk_preference": "balanced"
  }'
```

### 10交易对比较

```bash
curl -X POST http://127.0.0.1:8000/batch-risk-assessments \
  -H 'Content-Type: application/json' \
  -d '{
    "pairs": [
      "BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "ADA-USD",
      "DOGE-USD", "LTC-USD", "LINK-USD", "AVAX-USD", "DOT-USD"
    ],
    "side": "buy",
    "amount_per_pair": 10000,
    "venue": "kraken",
    "order_type": "market",
    "max_total_cost_pct": 0.8,
    "trading_fee_pct": 0.4,
    "involves_onchain_transfer": false
  }'
```

## 13. API列表

| 方法 | 路径 | 功能 |
|---|---|---|
| `POST` | `/risk-assessments` | 创建单交易评估 |
| `GET` | `/risk-assessments/{id}` | 读取当前进程中的评估 |
| `POST` | `/batch-risk-assessments` | 并行评估 2～20 个交易对，返回排名及分项贡献 |
| `GET` | `/health` | 服务健康检查 |
| `GET` | `/health/data-sources` | 免费数据源检查 |
| `GET` | `/health/llm` | Ollama和模型检查 |

## 14. 报告输出

### 市场状态与风险看板

[仓库中的示例看板](outputs/market-regime-dashboard.html)来自历史快照。生成合并后的实时看板前，先按第 11 节准备 SQLite 历史数据库。以下命令读取仓库附带的历史实验报告并采集新行情，输出到 Git 忽略的预览目录。

```bash
python -m scripts.live_regime_dashboard --history-db data/risk_history.db --output-dir outputs/live-preview
```

用浏览器打开 `outputs/live-preview/market-regime-dashboard.html`。看板包含顶部市场风险摘要、可展开的风险贡献度、实时市场状态、原始与调整基线及历史实验。结构化快照保存在同目录的 `market-regime-dashboard-data.json`。

### 批量风险报告

```bash
python -m scripts.live_batch_report --output-dir outputs/live-preview
```

同一目录下会生成 `multi-asset-risk-report.json`、`multi-asset-risk-report.md` 和 `multi-asset-risk-dashboard.html`。

### 数据质量故障回放

实验用 BTC-USD 和 ETH-USD 的公开行情快照作为基准。每轮要求两对均通过 `PASS` 校验，再注入订单簿缺失、订单簿过期 5 秒、过期 15 秒或 Kraken 行情返回 HTTP 503。报告记录闸门状态、置信度、风险贡献和排名变化。

```bash
python -m scripts.data_quality_experiment --capture data/quality-experiment-input.json --rounds 2
python -m scripts.data_quality_experiment --input data/quality-experiment-input.json
```

首条命令采集行情并执行回放。已有快照时，第二条命令可离线复现。结果保存在 `outputs/quality-experiment/` 的 JSON 和 Markdown 文件中。

## 15. 测试

```bash
python -m pytest -q
```

单元测试使用本地或模拟数据。实时检查可运行 `python -m scripts.live_smoke`，该命令会访问公开行情端点。

## 16. 环境变量

```bash
export REQUEST_TIMEOUT_SECONDS=12
export BOOK_MAX_AGE_SECONDS=2
export BOOK_MIN_COVERAGE_RATIO=1.2
export CROSS_SOURCE_DEVIATION_PCT=0.5
export CROSS_QUOTE_MAX_AGE_SECONDS=5
export CROSS_QUOTE_MAX_SKEW_SECONDS=2
export MIN_HISTORY_DAYS=30
export HISTORY_DB_PATH=data/risk_history.db

export LLM_PROVIDER=ollama
export LLM_BASE_URL=http://127.0.0.1:11434
export LLM_MODEL=deepseek-r1:1.5b-local
export LLM_TIMEOUT_SECONDS=120
```

## 17. 已知限制

- 目前只接入BTC链上数据；其他资产的原生链费用与拥堵尚未接入
- 默认手续费是估算，不代表用户账户真实费率
- REST K线返回长度有限，“7天回撤”实际使用接口可取得、最长不超过7天的数据
- 历史基线通过季度文件和每次评估追加，不是长期后台数据仓库
- 系统按请求触发，不会24小时持续监听或主动报警
- 评估结果保存在API进程内存；历史波动基线保存在SQLite
- 风险阈值是MVP规则，需要用长期回测和真实成交数据校准
- 本地1.5B模型适合摘要和排序，不应承担数值计算或自由决策

## 18. 项目结构

```text
btc_risk_agent/
├── analytics.py      # VWAP、成交成本、波动率、回撤
├── clients.py        # 市场与链上数据客户端
├── config.py         # 阈值和环境变量
├── engine.py         # 四类风险与总体规则
├── history.py        # SQLite历史基线
├── llm.py            # DeepSeek解释层与兜底
├── main.py           # FastAPI接口
├── models.py         # 数据模型
├── portfolio.py      # 多交易对评分、贡献度和可视化
├── quality.py        # 数据质量闸门
├── regime.py         # 市场状态识别
├── regime_baseline.py # 原始及 EWMA 波动率基线
├── regime_dashboard.py # 整合市场状态、风险贡献度与历史实验
├── report.py         # 单笔报告
└── service.py        # Agent工作流编排
```

## 19. 结论边界

每项结论都针对具体交易场所、交易对、方向、金额和数据时点，并受到订单簿可见深度和公开API质量限制。

“低风险”不代表不会亏损，“高风险”也不代表价格一定下跌。本项目衡量的是交易执行、当前波动环境、链上结算压力和证据可靠性，而不是未来收益。
