# TraceRAG

**一款能追踪检索过程的 RAG 工作平台。** 支持导入文档、PDF、表格或图片，融合使用 Hybrid RAG 和 Advanced RAG 的部分思想，提供可配置的检索优化项。支持用户可视化追踪 RAG 检索过程。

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

首次安装需联网下载依赖和本地模型。从 BGE-small 升级时，请重新运行 `setup_models.py` 下载 BGE-M3。首次打开旧索引会在本机重新生成向量，无需重新导入文档。之后可双击 `TraceRAG.cmd` 启动。

## 运行检索测试

打开「测试中心 → 内置数据集」，选择 20、100 或 200 题，加载后点击「新建检索测试」。内置 Kubernetes 文档使用独立索引，本地基线无需 API Key。[数据来源与质量报告](benchmarks/quality.md)

## 用 README.md 试问

点击首页任一示例问题，程序会自动导入并检索本仓库的 `README.md`。本地检索无需 API Key。

### TraceRAG 支持哪些文件格式？

TraceRAG 支持 PDF、DOCX、PPTX、XLSX、CSV、HTML、TXT、Markdown、常见代码文件和 PNG、JPEG、BMP、WebP、TIFF 图片。扫描页和图片默认通过本地 OCR 提取文字。

在「资料库」打开「解析报告」，可查看每个内容块的原文和元数据。

![README.md 的内容块与元数据](docs/images/blocks.png)

### 混合检索是如何工作的？

Hybrid RAG 结合语义向量检索和 BM25 关键词检索，通过[加权 RRF](docs/guide.md#加权-rrf) 融合排名并去重。可在检索设置和测试中心调整两路权重与 RRF 常数。点击「均衡检索」，可分别开启或关闭三项 Advanced RAG 优化。

- **查询改写** 根据上下文补全问题。
- **多询问生成** 用不同表述检索同一个问题。
- **重排序** 用 BGE 对候选片段重新评分。

点击回答下方的「检索过程」，可查看检索过程。

![README.md 的检索过程](docs/images/trace.png)

### 如何启用模型问答？

打开「模型设置」，选择服务商，核对模型 ID 和 API Base URL，按需填写 API Key，点击「启用模型问答」。支持 OpenAI、DeepSeek、通义千问、Claude、Gemini、Ollama 和自定义兼容接口。

查询改写和多询问生成共用一次额外请求，可能产生费用。

[使用指南](docs/guide.md) · [系统架构](docs/guide.md#系统架构) · [模型配置示例](.env.example) · [MIT 许可证](LICENSE)
