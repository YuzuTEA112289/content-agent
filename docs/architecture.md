# 架构设计

## 模块与关键接口

| 模块 | 源文件与接口 | 职责 |
| --- | --- | --- |
| 决策中枢 | `agent.py` · `ContentAgent.decide(data) -> dict` | 校验和编排，选出优先任务，返回实时指令和简明决策轨迹 |
| 输入解析 | `models.py` · `parse_snapshot(data) -> Snapshot` | 验证字段、长度和范围，统一阶段别名、数字、百分比和缺省值 |
| 直播流程与融合排序 | `strategy.py` · `Strategy.candidates(snapshot, signals, review)`、`rank(candidates)` | 根据时间、弹幕与后台指标生成候选并仲裁；配置由 `strategy.json` 提供 |
| 互动理解 | `interaction.py` · `analyze(comments, keyword_counts, flags) -> list[Signal]` |识别提问、负面和购买意向，聚合同义话题，支持同条弹幕命中多个话题 |
| 卖点拆解 | `sales.py` · `match(product, metrics, signal) -> TalkingPoints` | 将成分、规格、价格等结构信息转换成可展示的话术；匹配缺失时提示观众核对 |
| 大模型适配 | `llm.py` · `ChatCompletions.draft(stage, question, points) -> str \| None` | 用 Prompt 让模型从已审核要点中编排口播，验证结构，失败时交由离线规则生成 |
| 合规约束 | `compliance.py` · `Compliance.review(text) -> Review` | 审核原稿、产品话术、最终话术和动作；按规则替换命中内容并复核 |
| 展示和适配 | `server.py`、`__main__.py`、`web/` | 提供 HTTP、CLI 和 Web 界面；共用同一个决策入口 |
| 实时采集 | `live.py` · `LiveCapture`、`HttpSnapshotAdapter` | 从平台桥接地址拉取标准快照，或接收平台采集代理推送 |
| 会话聚合 | `session.py` · `SessionStore` | 按可选会话 ID 累计重复话题、合规拦截轮次和决策轨迹 |

## 数据流

```mermaid
flowchart TD
    A["Live snapshot"] --> B["Input validation"]
    B --> C["Intent and topic aggregation"]
    B --> D["Stage and metrics policy"]
    B --> E["Draft compliance review"]
    C --> F["Candidate ranking"]
    D --> F
    E --> F
    F --> G["Talking points and script"]
    G --> H["Final compliance review"]
    H --> I["Host cue and decision trace"]
```

每份快照独立计算。Web 每次选择样例或运行时发出一次 HTTP 请求。接入直播系统时，上游可以按秒或按事件投递最新窗口；切换执行结果和新阶段信息由调用方回填下一份快照。Agent 输出建议阶段，直播台负责实际跳转。

## 决策规则

互动模块先归一化全角字符和标点，使用同义词表聚合话题，并识别提问、负面反馈和购买意图。已出现在原始弹幕中的负面标记只标注该条；仅在汇总中出现的负面反馈可补充计数。同一话题的原始窗口计数和上游高频词计数取最大值，高频词同义项也取最大值，以降低重复统计。超出同义词表的重复提问按归一化文本精确聚合。

| 信号 | 默认规则 |
| --- | --- |
| 语义分 | `18 + 话题权重 + min(频次,6)×7 + min(负面,3)×10 + min(提问,3)×2 + min(购买意向,2)×4`，上限 100 |
| 高频互动 | 达 3 次加 6 分；互动下降且达 3 次时再加 5 分 |
| 不适反馈 | 有负面反馈或话题出现至少 2 次，默认 110 分 |
| 直播流程 | 开场预热 → 产品讲解 → 促单环节 → 互动答疑 → 收尾；距切换不超过 20 秒为 45 分，到点为 68 分；常规提示 10 分 |
| 库存和转化 | 库存为 0 默认 100 分，并去掉促单切换和购买候选；促单时在线至少 100 且转化率低于 2.5% 时，生成 47 分的提示 |
| 购买意向 | 处于促单且库存未报为 0 时，加 12 分 |
| 原稿违规 | 命中词库后形成替换候选，默认 120 分 |

按分数降序，平分时按合规、紧急互动、缺货、普通互动、阶段切换、转化、常规提示排序；同类互动再按频次和标识排序。默认高优先级阈值 70，中优先级阈值 45。可通过 `--strategy` 覆盖配置。

## 话术与合规

`compliance_rules.json` 提供 124 条样例规则，覆盖绝对化表述、医疗和疗效暗示、功效保证、价格承诺、权威背书。检测忽略全半角差异和空格标点，尽量按句替换命中片段，并复核完整口播。跨句命中时回退到规则所附的替代表述。词库是题目场景的规则样例，审核结果的「通过」表示该词库未命中。词库无法覆盖全部变体、上下文和品类要求。

选配模型时，Prompt 传入当前阶段、聚合后的标准问题、可用开场和预审后的候选要点。模型输出编号，程序校验编号范围、去重并要求保留首要回答。建立这条约束是为了让模型能编排现场口播，同时把可输出事实限制在已提供的商品资料中。云端模型会收到上述内容，部署方需自行决定可发送的商品数据范围。

当前版本通过规则对中文弹幕分类，适合演示和有明确词表的场景。对语义隐喻、新话题和行业术语，可以在 `interaction.py` 扩充权重与同义词表，并对相应商品信息增加话术匹配。
