# 部署说明

## 运行环境

| 项目 | 要求 |
| --- | --- |
| Python | 3.10 或更新版本 |
| Python 包 | 标准库，无需 `pip install` |
| 浏览器 | 现代桌面或移动浏览器，用于 Web 演示 |
| 端口 | 默认 127.0.0.1:8000，可用 `--port` 修改 |
| 模型 | 可选，兼容 Chat Completions 协议的本地或 HTTPS 服务 |

在解压后的 `content-agent` 目录启动。

```bash
python -m content_agent serve
python -m content_agent decide examples/questions.json
python -m unittest discover -s tests -v
```

Web 服务默认绑定回环地址，按 Ctrl+C 停止。该 HTTP 服务用于本地验证；正式接入建议由现有应用调用 `ContentAgent.decide`，或由已有 API 服务提供访问控制、TLS 和流量限制。

## 自定义策略

创建一个只写需要覆盖字段的 UTF-8 JSON 文件。例如将以下内容保存为 `my-strategy.json`。

```json
{
  "阶段切换窗口": 30,
  "到点切换分数": 72,
  "低转化阈值百分数": 3.0
}
```

```bash
python -m content_agent --strategy my-strategy.json serve --port 8080
```

`--strategy` 放在 `serve` 或 `decide` 前。默认值和支持的字段见 `content_agent/strategy.json`。更新合规词库后重新启动，并执行测试。

## 可选大模型接入

以已有的本地兼容服务为例，替换模型名称和端口后启动。

```bash
export CONTENT_AGENT_BASE_URL=http://127.0.0.1:11434/v1
export CONTENT_AGENT_MODEL=your-model-name
export CONTENT_AGENT_TIMEOUT=4
python -m content_agent serve
```

PowerShell 对应写法。

```powershell
$env:CONTENT_AGENT_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:CONTENT_AGENT_MODEL = 'your-model-name'
$env:CONTENT_AGENT_TIMEOUT = '4'
py -3 -m content_agent serve
```

| 变量 | 说明 |
| --- | --- |
| `CONTENT_AGENT_BASE_URL` | 模型 API 基地址，程序会追加 `/chat/completions`。远端须使用 HTTPS |
| `CONTENT_AGENT_MODEL` | 兼容端点接受的模型标识 |
| `CONTENT_AGENT_API_KEY` | 服务要求的 Bearer Token；本地无认证场景可省略 |
| `CONTENT_AGENT_TIMEOUT` | 网络超时秒数，默认 4，范围为大于 0 且不超过 30 |

模型只在普通互动类候选获选时参与编排，请用 `examples/questions.json` 验证。连接失败、超时、响应格式异常或编号越界时使用规则话术，输出的生成方式为「规则回退」。在本地测试中用兼容协议的模拟端点验证了正常响应和回退；真实服务的基础地址、模型标识与凭据由部署方配置。
