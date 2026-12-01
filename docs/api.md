# API 文档

启动 `python -m content_agent serve` 后，默认基地址为 `http://127.0.0.1:8000`。请求和响应均使用 UTF-8。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /` | Web 演示 |
| `GET /health` | 服务状态、是否已配置模型 |
| `GET /api/examples/{name}` | 读取样例。名称可取 `questions`、`conflict`、`compliance` |
| `POST /api/decide` | 接收一个直播快照，要求 `Content-Type: application/json` |
| `GET /api/sessions/{session_id}` | 查询会话累计摘要 |
| `GET /api/sessions/{session_id}/report` | 查询会话摘要和最近决策轨迹 |
| `POST /api/live/connect` | 拉取并校验一份快照后连接直播平台桥接地址 |
| `POST /api/live/capture` | 拉取一次实时快照并立即决策 |
| `POST /api/live/ingest` | 平台回调或采集代理推送实时快照 |
| `POST /api/live/douyin/callback` | 接收并验签抖音官方 `live_comment` 回调 |
| `GET /api/live/douyin/snapshot` | 拉取已验签的新评论作为 ContentAgent 快照 |
| `POST /api/live/disconnect` | 断开会话采集源 |
| `GET /api/live/status/{session_id}` | 查询采集状态 |

## 输入

四个数据对象及待审核话术均可省略。字段为空或未知时省略相应值；需要清空数组或文本时可使用 `[]` 或 `""`。

| 路径 | 类型 | 说明 |
| --- | --- | --- |
| 直播状态.当前阶段 | 字符串 | 开场预热、产品讲解、促单环节、互动答疑、收尾。缺省为产品讲解 |
| 直播状态.已讲解时长 | 整数 | 当前阶段已进行秒数，缺省 0 |
| 直播状态.计划讲解时长 | 正整数 | 当前阶段计划秒数，缺省 300 |
| 直播状态.当前产品 | 字符串 | 商品展示名，允许省略 |
| 弹幕数据.最近30条弹幕 | 字符串数组 | 当前窗口弹幕，最多 200 条，每条最多 200 字符 |
| 弹幕数据.弹幕分析.高频词 | 对象 | 词 → 非负整数频次，最多 60 项 |
| 弹幕数据.弹幕分析.负面言论 | 字符串数组 | 已识别的负面弹幕 |
| 商品数据.sku_id | 字符串或非负整数 | 商品 SKU |
| 商品数据.产品名称 | 字符串 | 当前商品名称，可覆盖直播状态中的名称 |
| 商品数据.规格 / 价格 | 字符串 / 数字或数字字符串 | 规格如 `"30 ml"`，价格单位为元 |
| 商品数据.成分 / 功效 | 字符串数组 | 商品资料，分别最多 30 项 |
| 商品数据.已核实信息 | 对象 | 键值均为字符串。支持适用肤质、肤质、适用人群、使用方法、用法、发货、配送、售后、退换、小样、赠品、完整成分 |
| 后台数据.在线人数 / 库存 | 整数 | 当前快照数值，允许 0 |
| 后台数据.实时评论趋势 | 字符串 | 例如上升、下降、持平。下降或下滑参与打分 |
| 后台数据.转化率 | 数字或字符串 | 百分数，如 `2.3`、`"2.3"` 或 `"2.3%"` 均表示 2.3% |
| 待审核话术 | 字符串 | 可选，最多 2000 字符。命中风险时生成替换候选 |

兼容 `直播阶段`、`产品数据`、`最近弹幕`、`当前在线人数` 等常见别名。完整请求体见 `examples/`。

可选字段 `会话ID` 用于将连续快照归入同一场直播。会话只保存在服务进程内，重启后清空；会话数据可用于累计重复话题、合规拦截次数和决策轨迹。

实时采集要求直播平台提供一个标准快照桥接接口。连接示例：

```bash
curl -s http://127.0.0.1:8000/api/live/connect \
  -H 'Content-Type: application/json' \
  -d '{"会话ID":"live-001","地址":"http://127.0.0.1:9000/live/snapshot","API密钥":"optional-bridge-token"}'

curl -s http://127.0.0.1:8000/api/live/capture \
  -H 'Content-Type: application/json' \
  -d '{"会话ID":"live-001"}'
```

连接时会先对桥接地址发起一次 GET 请求，并校验返回的 JSON 是否符合直播快照字段要求；通过后才记为已连接。后续每次拉取也会重新校验。可选的 `API密钥` 会作为 `Authorization: Bearer ...` 请求头发送给桥接服务；项目不会把该密钥写入会话报告。状态接口返回 `采集状态`、`快照校验`、`最近成功时间` 和 `最近错误`。

采集地址每次拉取的响应必须是项目定义的直播快照格式。除下方说明的抖音官方评论回调外，其他平台 SDK、账号登录、授权和数据类型应由平台桥接服务负责；本项目不接受直播间页面链接，也不直接存储平台凭据。

## 抖音官方评论回调

通过以下环境变量启用回调。三个配置必须同时设置；签名密钥应与抖音控制台的推送签名密钥一致，直播间 ID 用于拒绝其他房间的回调。快照 API 密钥用于保护内部快照读取接口，不要复用或公开平台签名密钥。

| 环境变量 | 说明 |
| --- | --- |
| `DOUYIN_CALLBACK_SECRET` | 平台推送签名密钥，1–99 个 ASCII 字符 |
| `DOUYIN_ROOM_ID` | 唯一允许接收的直播间 ID |
| `DOUYIN_SNAPSHOT_API_KEY` | `GET /api/live/douyin/snapshot` 的 Bearer 密钥，至少 16 个字符 |

抖音控制台回调地址需指向可公网访问的 HTTPS URL：`https://<域名>/api/live/douyin/callback`。服务端先检查 `x-msg-type`、`x-nonce-str`、`x-roomid`、`x-timestamp` 和 `x-signature`，再对收到的原始 UTF-8 请求体按抖音文档规则计算 MD5/Base64 签名；签名或房间不匹配返回 401，数据格式错误返回 400。合法回调快速返回 200，评论按 `msg_id` 去重，只保留评论文本，不保存昵称、头像或用户标识。

在工作台的实时采集配置中，快照地址填 `http://127.0.0.1:8000/api/live/douyin/snapshot`，API 密钥填 `DOUYIN_SNAPSHOT_API_KEY`。每次快照读取会取出新评论，最多缓冲 200 条待处理评论；没有新评论时返回空评论数组。事件缓冲和去重记录只保存在内存中，服务重启会清空。

此能力依赖抖音直播玩法的评论互动数据权限、已上传且在直播间挂载的玩法版本，以及控制台中的回调配置；本项目不会自动申请权限或调用启动任务 API。官方能力只推送符合特殊指令/关键词条件的评论，可能重复或丢失；不提供在线人数或商品库存。对应平台文档：[评论互动能力](https://developer.open-douyin.com/docs/resource/zh-CN/interaction/jierushuoming/hudongshuju/pinglunshuju)、[数据开放说明](https://developer.open-douyin.com/docs/resource/zh-CN/interaction/develop/server/live-room-scope/data-open/data-open-desc)。

```bash
curl -s http://127.0.0.1:8000/api/decide \
  -H 'Content-Type: application/json' \
  --data-binary @examples/conflict.json
```

Windows PowerShell 可使用 `curl.exe` 并把命令写在一行。CLI 可直接传入上述文件路径，也支持 `python -m content_agent decide -` 从标准输入读取。

## 输出

`实时指令` 包含如下字段，以下取自流程冲突样例。

```json
{
  "实时指令": {
    "优先级": "高",
    "建议话术": "如果使用时感到不适，请先停止使用，并联系售后反馈。",
    "动作建议": "暂停促单，提示售后入口并邀请对方私下提供订单信息。",
    "触发依据": "弹幕中「使用不适」出现 2 次，其中 2 条为负面反馈。",
    "合规检查": "通过"
  }
}
```

同一响应还有 `决策详情`，包括当前阶段、建议阶段、剩余秒数、生成方式（规则、大模型、规则回退）、冲突处理说明、前八个话题、前八个候选和合规命中。候选的 `已选` 表示本轮实际采用该条。合规检查可能为通过、已替换、待审核话术已拦截。

| HTTP 状态 | 条件 |
| --- | --- |
| 200 | 请求成功 |
| 400 | JSON 或字段校验失败 |
| 401 | 抖音回调签名/直播间不匹配，或快照 API 密钥无效 |
| 404 | 路径不存在 |
| 411 | 缺少合法的 Content-Length |
| 413 | 请求体超过 256 KiB |
| 415 | 接口收到其他媒体类型 |
| 503 | 抖音评论回调尚未配置 |

错误响应形如 `{"错误":"计划讲解时长必须大于 0"}`。CLI 输入错误返回退出码 2。
