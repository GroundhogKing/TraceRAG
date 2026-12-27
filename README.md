# TraceRAG

**TraceRAG 是一款可追踪检索过程的 RAG 平台。** 支持多文档知识库、片段溯源和检索策略评测。

Windows 桌面端 · [Linux / Docker 独立服务](docs/server.md) · Python 3.13 · LangChain · ChromaDB · SQLite

![用 README.md 回答文件格式问题](docs/images/chat.png)

## 快速启动

### Windows 桌面端

安装 64 位 Python 3.13，在项目根目录打开 PowerShell。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_models.py
.\.venv\Scripts\python.exe -m rag_studio
~~~

首次安装需联网下载依赖和模型，之后可双击 `TraceRAG.cmd` 启动。旧版用户请参阅[向量模型升级](docs/guide.md#向量模型升级)。

在「资料库」[新建知识库](docs/guide.md#知识库与批量导入)，拖入文件夹后点击「在库中提问」。测试中心提供[40 篇文档、400 道题](docs/guide.md#内置数据集)，支持离线评测与[自动调优](docs/guide.md#自动调优)。

从左侧打开 [MCP 服务](docs/guide.md#mcp-服务) 或 [REST API](docs/guide.md#只读-rest-api)，选择要开放的能力并启动，即可让本机客户端检索知识库、浏览目录或读取文档全文。

### 独立 Server（Linux / Docker Compose）

在安装了 Docker 和 Compose 插件的 Linux x86-64 主机上，从项目根目录运行以下命令。首次启动会下载检索模型，并用 README 创建独立的演示知识库，无需启动桌面端。

~~~bash
mkdir -p imports
cp -n .env.server.example .env.server
docker compose build server
docker compose run --rm server init-token
docker compose run --rm server models
docker compose run --rm server create-base demo
docker compose run --rm server import --base demo /app/README.md
docker compose up -d --wait
curl -fsS http://127.0.0.1:8765/healthz
~~~

返回 `ok` 后，在同一主机上用支持 Streamable HTTP 的客户端连接 `http://127.0.0.1:8765/mcp`，配置 [Bearer 令牌](docs/server.md#连接客户端) 即可检索知识库和读取文档。已有实例只需运行 `docker compose up -d`。默认仅限本机访问，远程接入、文档导入和 Python 直接启动见[独立 Server 部署指南](docs/server.md)。

### 只读 REST API（可选）

独立 Server 默认关闭 REST。按上面的 Docker 步骤启动后，在 `.env.server` 中设置 `TRACERAG_REST_ENABLED=true`，然后在宿主机执行以下命令，用现有 MCP 令牌列出知识库。

~~~bash
docker compose up -d --wait --force-recreate server
TOKEN=$(docker compose exec -T server cat /var/lib/tracerag/mcp.key)
curl -fsS -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/api/v1/bases
unset TOKEN
~~~

用返回的 `knowledge_base_id` 调用 `POST /api/v1/search` 即可检索。默认模板启用 REST 后会开放全部六个只读接口，包括文档全文。检索示例、接口开关和 Swagger UI 见 [REST API 指南](docs/server.md#rest-api)。

## 用 README.md 试问

点击首页任一示例问题，程序会自动导入并检索本仓库的 `README.md`。本地检索无需 API Key。

### TraceRAG 支持哪些文件格式？

TraceRAG 支持 PDF、DOCX、PPTX、XLSX、CSV、HTML、TXT、Markdown、常见代码文件和 PNG、JPEG、BMP、WebP、TIFF 图片。扫描页和图片默认通过本地 OCR 提取文字。

### 混合检索是如何工作的？

混合检索结合语义向量检索和 BM25 关键词检索，通过[加权 RRF](docs/guide.md#加权-rrf) 融合排名并去重。返回 Top K 时，每路最多召回 2K 条，开启重排序后最多复核 2K 条。点击「检索过程」可查看各阶段结果。

### 如何启用模型问答？

打开「模型设置」，选择服务商，核对模型 ID 和 API Base URL，按需填写 API Key，点击「启用模型问答」。默认开启流式输出，可在生成时点击「停止生成」。使用外部服务前请查看[模型设置与隐私](docs/guide.md#模型设置与隐私)。

[使用指南](docs/guide.md) · [系统架构](docs/guide.md#系统架构) · [模型配置示例](.env.example) · [MIT 许可证](LICENSE)
