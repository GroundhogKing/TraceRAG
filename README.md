# TraceRAG

**TraceRAG 是一款可追踪检索过程的桌面 RAG 平台。** 支持多文档知识库、片段溯源和检索策略评测。

Windows · Python 3.13 · PySide6 · LangChain · ChromaDB · SQLite

![用 README.md 回答文件格式问题](docs/images/chat.png)

## 快速启动

安装 64 位 Python 3.13，在项目根目录打开 PowerShell。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_models.py
.\.venv\Scripts\python.exe -m rag_studio
~~~

首次安装需联网下载依赖和模型，之后可双击 `TraceRAG.cmd` 启动。旧版用户请参阅[向量模型升级](docs/guide.md#向量模型升级)。

在「资料库」[新建知识库](docs/guide.md#知识库与批量导入)，拖入文件夹后点击「在库中提问」。测试中心提供[40 篇文档、400 道题](docs/guide.md#内置数据集)，支持离线评测与[自动调优](docs/guide.md#自动调优)。

## 用 README.md 试问

点击首页任一示例问题，程序会自动导入并检索本仓库的 `README.md`。本地检索无需 API Key。

### TraceRAG 支持哪些文件格式？

TraceRAG 支持 PDF、DOCX、PPTX、XLSX、CSV、HTML、TXT、Markdown、常见代码文件和 PNG、JPEG、BMP、WebP、TIFF 图片。扫描页和图片默认通过本地 OCR 提取文字。

### 混合检索是如何工作的？

混合检索结合语义向量检索和 BM25 关键词检索，通过[加权 RRF](docs/guide.md#加权-rrf) 融合排名并去重。返回 Top K 时，每路最多召回 2K 条，开启重排序后最多复核 2K 条。点击「检索过程」可查看各阶段结果。

### 如何启用模型问答？

打开「模型设置」，选择服务商，核对模型 ID 和 API Base URL，按需填写 API Key，点击「启用模型问答」。默认开启流式输出，可在生成时点击「停止生成」。使用外部服务前请查看[模型设置与隐私](docs/guide.md#模型设置与隐私)。

[使用指南](docs/guide.md) · [系统架构](docs/guide.md#系统架构) · [模型配置示例](.env.example) · [MIT 许可证](LICENSE)
