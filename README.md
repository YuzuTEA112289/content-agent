# ContentAgent · 直播内容决策 Agent

ContentAgent 接收一份直播快照，结合弹幕、商品资料、当前阶段与后台指标，给出主播建议话术、现场动作、触发依据和合规检查结果。三个内置样例覆盖高频弹幕、流程冲突和违规替换。

## 本地运行

解压后进入 `content-agent` 目录。需要 Python **3.10+**，默认离线运行，依赖均来自 Python 标准库。

```bash
python -m content_agent serve
```

用浏览器打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。点击顶部样例会自动生成结果，也可以修改左侧 JSON，再点「运行决策」。若端口被占用，将启动命令改为 `python -m content_agent serve --port 8080`，并使用相应地址。

```bash
python -m content_agent decide examples/questions.json
python -m content_agent decide examples/conflict.json
python -m content_agent decide examples/compliance.json
python -m unittest discover -s tests -v
```

macOS 或 Linux 若命令名是 `python3`，将上面的 `python` 换成 `python3`。Windows 也可使用 `py -3`。

## 演示顺序

| 样例 | 输入变化 | 预期表现 |
| --- | --- | --- |
| 高频弹幕 | 油皮、油性和混油等问法，附带弹幕统计 | 聚合得到 3 次肤质相关信号；引用商品资料中的成分，提示核对适用肤质 |
| 流程冲突 | 产品讲解到点，同时出现使用不适反馈 | 弹幕反馈 110 分排在切换 68 分之前，建议暂缓进入促单 |
| 违规替换 | 原稿含价格及功效保证，附带一条规格说明 | 命中两类规则，替换风险表述并保留规格说明 |

`demo.mp4` 是 42 秒的命令行演示，基于三个样例的实际程序输出。

## 可选会话能力

Web 工作台会为本场直播生成会话 ID，并累计重复话题、合规拦截轮次和决策轨迹。外部调用可在直播快照中增加：

```json
{
  "会话ID": "live-20261130-001"
}
```

随后可查询：

- `GET /api/sessions/live-20261130-001`
- `GET /api/sessions/live-20261130-001/report`

会话数据位于内存中；进程重启后清空。生产接入可将该接口替换或持久化到数据库。

## 实时采集接入

项目不直接抓取抖音、快手等平台私有协议。应由平台授权的采集代理或直播中台提供一个标准快照接口：

```text
直播平台 SDK / 弹幕网关
  -> 平台采集代理
  -> GET  http://127.0.0.1:9000/live/snapshot
  -> ContentAgent /api/live/capture
  -> 主播指令
```

采集代理返回本项目的直播快照格式，平台账号和密钥只保留在采集代理中。工作台支持：

- 配置实时快照地址和可选的桥接服务 API 密钥。
- 连接时拉取一次快照并校验字段；格式无效或服务不可达时会显示错误，不会报告连接成功。
- 单次拉取并决策。
- 每 3 秒自动轮询。
- 查看采集状态并主动断开采集源。
- 同时将快照写入会话轨迹。

平台回调也可直接调用 `/api/live/ingest` 推送快照。项目不接受直播间页面链接，也不负责平台登录或启动抖音推送任务。

### 抖音官方评论回调（有限能力）

项目可接收抖音直播玩法的 `live_comment` 官方回调，并按平台文档校验签名。该能力只会收到平台配置的特殊指令/关键词评论，不是直播间全部弹幕；平台还可能重复或丢失评论。官方直播玩法文档当前列出的数据类型不包含在线人数或商品库存，本项目不会从评论回调推断这些数值。

启用前需要：直播玩法应用已具备评论互动数据能力、已上传可运行版本并在直播间挂载；在平台配置公网可达的 HTTPS 回调地址和签名密钥；服务器对外开放回调地址。项目只接收评论，不调用抖音 API 启动任务。

Windows PowerShell 启动前设置配置（请替换为控制台中配置的房间 ID 和自行生成的快照 API 密钥；不要把密钥提交到代码库）：

```powershell
$env:DOUYIN_ROOM_ID = "<直播间ID>"
$env:DOUYIN_CALLBACK_SECRET = "<平台回调签名密钥>"
$env:DOUYIN_SNAPSHOT_API_KEY = "<至少16字符的随机密钥>"
python -m content_agent serve --host 127.0.0.1 --port 8000
```

将抖音控制台的回调 URL 配置为 `https://<你的域名>/api/live/douyin/callback`，由 HTTPS 反向代理或安全隧道只转发该回调路径到本服务；不要直接把本地 8000 端口暴露到公网。工作台连接实时采集时，快照地址使用 `http://127.0.0.1:8000/api/live/douyin/snapshot`，API 密钥填写 `DOUYIN_SNAPSHOT_API_KEY`。每次采集会取出新收到的评论；缓冲区最多保留 200 条待处理评论。

## 文档

- [架构设计](docs/architecture.md)覆盖模块接口、数据流、决策规则与扩展边界。
- [API 文档](docs/api.md)包含输入输出字段、错误码及调用示例。
- [部署说明](docs/deployment.md)包含模型接入、策略配置和运行命令。
