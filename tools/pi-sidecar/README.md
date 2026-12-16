# Pi 对话服务

编辑器通过 FastAPI 调用此服务。只使用数据导入、统计和报告生成功能时，无需启动对话服务。

## 配置对话模型

需要 Node.js 22.19 或更高版本，以及支持工具调用的模型。DAT 的 API 传入模型 ID 和推理档位。Pi 从自己的配置读取服务地址和凭据，两者可以使用同一模型服务。

如果 Pi 已在 `magpie` 下配置了可用模型，直接使用它的 `id`。首次配置时，打开用户目录下的 `~/.pi/agent/models.json`。如果设置了 `PI_CODING_AGENT_DIR`，则使用该目录下的 `models.json`。文件已存在时，合并需要的条目，保留原有配置。

下面以兼容 OpenAI Chat Completions 的服务为例。`magpie` 是 DAT 查找模型时使用的提供方名称。将 `baseUrl` 和 `your-model-id` 换成服务商提供的地址和模型 ID。

```json
{
  "providers": {
    "magpie": {
      "baseUrl": "https://api.example.com/v1",
      "api": "openai-completions",
      "apiKey": "$DAT_CHAT_API_KEY",
      "models": [{ "id": "your-model-id", "input": ["text", "image"] }]
    }
  }
}
```

在启动本服务的终端设置环境变量 `DAT_CHAT_API_KEY`。例如在 Bash 中执行以下命令后输入密钥，按回车确认。请勿将真实密钥写入仓库。

```bash
read -rsp 'API Key > ' DAT_CHAT_API_KEY
export DAT_CHAT_API_KEY
```

在 DAT 的 **系统配置 → 问答模型** 中保存同一个 `LLM_MODEL`。如果模型 ID 自带斜杠，保留完整 ID，无需额外加上 `magpie/`。其他协议和参数见 [Pi 模型配置](https://docs.pi.dev/latest/models-configuration)。

## 启动和检查

在仓库根目录执行以下命令。运行环境需要能访问已配置的 Pi 模型。首次使用或依赖锁文件更新后执行 `npm ci`，平时在服务目录运行 `node server.mjs` 即可。

```bash
cd tools/pi-sidecar
npm ci
node server.mjs
```

服务默认监听 `127.0.0.1:8791`。FastAPI 通过 `PI_SIDECAR_URL` 连接它。访问 `GET /health` 可查看会话数量、默认模型、活跃会话的实际模型。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `PI_SIDECAR_PORT` | `8791` | 监听端口 |
| `PI_SIDECAR_API` | `http://127.0.0.1:8010` | 工具访问的 DAT API |
| `PI_SIDECAR_PROVIDER` | `magpie` | 未指定模型时使用的提供方 |
| `PI_SIDECAR_MODEL` | `opencode-go/deepseek-v4.1-flash` | 默认模型标识 |
| `PI_SIDECAR_THINKING` | 继承 Pi 设置 | 请求未指定 `thinkingLevel` 时使用的推理档位 |
| `PI_SIDECAR_TTL` | `1800000` | 空闲会话保留时间，毫秒 |
| `PI_SIDECAR_TIMEOUT` | `90000` | 单轮对话超时，毫秒 |
| `PI_SIDECAR_ABORT_SETTLE` | `3000` | 取消后等待会话停止的时间，毫秒 |

在 **系统配置 → 模型服务 → Pi 对话模型** 填写 Pi 已注册的完整模型标识（`PI_CHAT_MODEL`），格式为 `服务商/模型ID`，模型 ID 中的斜杠原样保留。报告模型地址与凭据不会交给 Pi。填写了 `LLM_BASE_URL` 时必须单独指定对话模型。没有填写地址和对话模型时，依次读取显式配置的 `LLM_MODEL` 或对话服务默认值。找不到指定模型会停止请求并提示修改配置，不会改用默认模型或其他服务商。

新版 DAT API 会在发送消息前读取 `/health`，确认对话服务支持严格选模。`modelSelectionProtocol` 为 `2` 且 `strictModelSelection` 为 `true` 才会发送指定模型；旧版或协议不兼容的对话服务会返回 503，消息不会发送，也不会记入对话历史。更新 DAT 后需要重启正在运行的对话服务。

保存后，已有会话在下一轮切换模型和思考档位，保留对话历史。`LLM_REASONING_EFFORT=off` 请求关闭思考，留空使用默认档位。回复返回实际的 `model` 和 `thinking_level`。更改 Pi 注册表后需重新启动对话服务。

`POST /chat` 返回 JSON，`POST /chat/stream` 返回逐行 JSON。两者都要求非空的 `conversationId` 和 `text`，同一会话已有请求在执行时返回 409。切换用户或档案时请更换会话标识。

[服务端工具清单](server.mjs)限定了档案查询、方案校验和编辑提案的范围。工具不提供通用文件读写或命令执行能力。读取报告结构时优先使用 `context.draftChapters`，空数组表示草稿没有章节。未提供草稿时才用 `structure=true` 读取已保存的结构。流式响应通过 `draftOp` 发送提案，由用户在编辑器中审阅。接入方调用方式见[对话接口](../../docs/integration.md#6-对话)。
