# RenderDoc MCP Ultimate

**一个搞定 RenderDoc 帧调试的 MCP 服务器——同时支持 MCP 1.0 与 2.0，
headless 与 live 双模式，零运行时依赖。**

[English](README.md) · [工具目录](docs/TOOLS.md) · [协议说明](docs/PROTOCOL.md) ·
[覆盖台账](docs/COVERAGE.md) · [设计](docs/DESIGN.md) · [九仓审计](docs/AUDIT.md)

市面上有九个开源 RenderDoc MCP 项目，各自解决了一部分问题：headless 回放、
qrenderdoc live 桥、一键诊断、diff、断言、异步报告、多客户端 Hub、
eval 式内省。本项目把这些机制提炼融合（原创实现，见 [NOTICE.md](NOTICE.md)），
并补上它们都没有的：崩溃/ABI 隔离、面向 MCP 2.0 无状态的显式 capture 句柄、
启发式结论的证据标注、以及对最新 RenderDoc v1.47 的支持。

## 亮点

- **MCP 1.0 + 2.0 同一端点。** legacy 握手版本 `2024-11-05` … `2025-11-25`
  与无状态 `2026-07-28`（`server/discover`、每请求 `_meta`、HTTP 头校验），
  stdio 与 Streamable HTTP 都支持，按请求识别时代，不绑 SDK 版本。
- **三后端一工具面。** headless 子进程回放 `.rdc`（隔离崩溃与 ABI）、
  qrenderdoc live 桥扩展复用你已打开的 capture（多窗口）、
  `renderdoccmd` 做 capture/inject/convert/缩略图。
- **68 个工具分档。** `core` 31 个（默认，省上下文）、`full` 66 个
  （加描述符/Shader 热编辑/sections/报告）、`expert` 68 个
  （加 live API 搜索与门控的 `eval_python`，不加 `--enable-eval` 不启用）。
- **摘要优先、分页、有界。** 先 overview/pass 列表再下钻；列表都支持
  `limit`/`offset`；字节/文本截断有显式标记。
- **证据标注。** 每个结果标注 `measured/derived/estimated/heuristic/synthetic`，
  移动 GPU 猜测不会冒充计数器实测。
- **diff + 断言进 CI。** 双 capture 对比（summary/draws/pipeline/resources/
  framebuffer），断言 draw 数、像素值、管线状态、debug 日志干净，
  CLI 失败返回非零退出码。
- **跟最新 RenderDoc。** 目标 v1.47（2026-10），并内省正在运行的
  `renderdoc` 模块（`search_api`），新 API 不用等更新；旧安装也能用。
- **零依赖。** Python ≥ 3.10 标准库。不打包 RenderDoc 二进制，自动发现你的安装。

## 快速开始

```bash
pip install .            # 或免安装：PYTHONPATH=src python3 -m renderdoc_mcp_ultimate
renderdoc-mcp-ultimate doctor          # 检查 RenderDoc 发现
renderdoc-mcp-ultimate print-config    # 生成 MCP 客户端配置
renderdoc-mcp-ultimate demo            # 合成数据端到端演示，无需 RenderDoc
```

客户端配置示例：

```json
{
  "mcpServers": {
    "renderdoc": { "command": "renderdoc-mcp-ultimate", "args": ["--profile", "core"] }
  }
}
```

然后对 agent 说：*「打开 frame.rdc，给我帧概览，找最慢的 pass，
并告诉我中心像素为什么是黑的。」*

### Live 模式（qrenderdoc）

```bash
renderdoc-mcp-ultimate install-extension
```

重启 qrenderdoc，在 Tools → Manage Extensions 启用
**RenderDoc MCP Ultimate Bridge**，打开 capture。`open_capture` 不带 path
即 attach；`live_ui` 可让 UI 跳到指定 event/纹理。

### HTTP 与 CLI/CI

```bash
renderdoc-mcp-ultimate serve --http --port 8765 --token "$RENDERDOC_MCP_TOKEN"
renderdoc-mcp-ultimate call frame_overview --capture frame.rdc
renderdoc-mcp-ultimate call assert_check --capture frame.rdc \
  --args '{"assertions":[{"kind":"count","field":"draws","op":"le","expected":500},{"kind":"clean"}]}'
```

环境变量：`RENDERDOC_PATH`、`RENDERDOC_MODULE_PATH`、`RENDERDOC_CMD`、
`RENDERDOC_PYTHON`（与模块 ABI 匹配的解释器，v1.46+ 自带 Python 3.8）、
`RENDERDOC_MCP_ROOTS`（文件访问根目录限制）、`RENDERDOC_MCP_TOKEN`（仅限入站 HTTP 认证）。

使用 `backend=remote` 跨机回放时，将 `RENDERDOC_MCP_REMOTE` 设为可信服务的完整 MCP 地址，
用 `RENDERDOC_MCP_REMOTE_TOKEN` 单独配置出站认证。建议使用 HTTPS 或可信隧道。
如果传入 `remote_url`，必须与配置完全一致。未配置时仅允许本机回环地址，不跟随重定向。
`RENDERDOC_MCP_READONLY=1` 禁止写操作，仍可直接返回报告和纹理数据。

## 验证状态（诚实标注）

协议双版本（stdio+HTTP）、工具注册、mock 端到端、CLI、扩展安装均有测试覆盖
（`python3 -m unittest discover -s tests`）。**真实 RenderDoc 回放在构建环境
未验证**（该环境无 RenderDoc/GPU）：headless/live 路径按 v1.47 官方 Python API
编写，缺 RenderDoc 时明确报错降级。先在你的机器上跑 `doctor`；
欢迎回传真实 capture（Vulkan/D3D11/D3D12/GL/GLES/Android）的验证结果。

## 仓库结构与贡献

`src/` 服务器与后端，`extension/` qrenderdoc live 桥，`docs/` 审计/设计/
协议/工具/覆盖台账，`tests/` 测试（mock 后端，无需 RenderDoc），
`skills/` agent 工作流技能。贡献先读 [AGENTS.md](AGENTS.md)；
当前最有价值的贡献是真实 capture 的验证回传。

## 许可证

MIT。原创实现；机制借鉴来源见 [NOTICE.md](NOTICE.md)。
RenderDoc 版权归 Baldur Karlsson 及贡献者；本项目与 RenderDoc 官方无关。
