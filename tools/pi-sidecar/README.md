# Pi 对话服务

编辑器通过 FastAPI 调用此服务。只使用数据导入、统计和报告生成功能时，无需启动对话服务。

在仓库根目录执行以下命令。运行环境需要能访问已配置的 Pi 模型。

```bash
cd tools/pi-sidecar
npm ci
node server.mjs
```

服务默认监听 `127.0.0.1:8791`。FastAPI 通过 `PI_SIDECAR_URL` 连接它。访问 `GET /health` 可查看会话数量、默认模型、活跃会话的实际模型和回退情况。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `PI_SIDECAR_PORT` | `8791` | 监听端口 |
| `PI_SIDECAR_API` | `http://127.0.0.1:8010` | 工具访问的 DAT API |
| `PI_SIDECAR_PROVIDER` | `magpie` | 回退时使用的默认模型提供方 |
| `PI_SIDECAR_MODEL` | `opencode-go/deepseek-v4.1-flash` | 默认模型标识 |
| `PI_SIDECAR_THINKING` | 继承 Pi 设置 | 请求未指定 `thinkingLevel` 时使用的推理档位 |
| `PI_SIDECAR_TTL` | `1800000` | 空闲会话保留时间，毫秒 |
| `PI_SIDECAR_TIMEOUT` | `90000` | 单轮对话超时，毫秒 |
| `PI_SIDECAR_ABORT_SETTLE` | `3000` | 取消后等待会话停止的时间，毫秒 |

新会话先在 `magpie` 查找请求的模型，未指定时使用默认模型标识。找不到时依次尝试配置的默认提供方与模型、内置备用模型。实际选择以 `/health` 的 `models` 和 `fallbacks` 为准。

`POST /chat` 返回 JSON，`POST /chat/stream` 返回逐行 JSON。两者都要求非空的 `conversationId` 和 `text`，同一会话已有请求在执行时返回 409。切换用户或档案时请更换会话标识。

[服务端工具清单](server.mjs)限定了档案查询、方案校验和编辑提案的范围。工具不提供通用文件读写或命令执行能力。读取报告结构时优先使用 `context.draftChapters`，空数组表示草稿没有章节。未提供草稿时才用 `structure=true` 读取已保存的结构。流式响应通过 `draftOp` 发送提案，由用户在编辑器中审阅。接入方调用方式见[对话接口](../../docs/integration.md#6-对话)。
