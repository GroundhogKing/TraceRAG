# TraceRAG-Bench Lite v2.1

[修订数据包](TraceRAG-Bench-Lite-v2.1.zip)包含 40 篇中文文档、1,188 个片段和 400 道已标注问题。语义理解和关键词匹配各 200 题。每篇文档各有 5 道语义题和 5 道关键词题。

| 编号 | 主文档主题 | 文档 | 题目 |
| --- | --- | ---: | ---: |
| D01–D20 | Kubernetes | 20 | 200 |
| D21–D30 | 深度学习 | 10 | 100 |
| D31–D39 | Linux 与计算机系统 | 9 | 90 |
| D40 | AI 辅助软件工程 | 1 | 10 |

在「测试中心 → 内置数据集」选择快速 40、标准 200 或完整 400 题。三个子集共用独立的 40 篇文档，个人资料库不参与检索。旧实验可切换到[原版 v1.0](TraceRAG-Bench-Lite-v1.0.zip)，继续使用 20 篇文档与 20、100、200 题三档。普通 JSON 导入不会创建独立索引。

## v2.1 证据修订

在 [v2.0](TraceRAG-Bench-Lite-v2.0.zip) 上修订 44 题，共 620 条证据。文档、分块、问题与子集不变。见[逐项依据](evidence.tsv)和[质量报告](quality.md)。在项目根目录运行 `python benchmarks/review.py` 可用仓库中的原包和修订表重新生成 v2.1，无需下载语料或调用模型。

## v2.0 合并方式

保留 v1.0 的题目和文档编号。新增 Semantic 的 D01–D20 顺延为 D21–D40，题号、文件名、跨文档引用和片段映射同步更新。原文、问题、证据内容及等级保持不变。每档拼接对应的两个原始子集，数据包版本为 2.0，导入 JSON 格式版本仍为数字 2。

若需重新生成原始合并包，请在项目根目录运行 `python benchmarks/merge.py <Semantic原包路径>`。脚本校验两份原包的 SHA-256，只读数据和许可文件，并覆盖生成 v2.0 ZIP。Semantic 原包需另行提供。

## 来源与许可

新增正文来自[《动手学深度学习》](https://github.com/d2l-ai/d2l-zh/tree/e6b18ccea71451a55fcd861d7b96fddf2587b09a)、[Linux 101](https://github.com/ustclug/Linux101-docs/tree/6c01c182a984afc7000d6268bf77217159812e14)和 [Vibe Coding 指南](https://github.com/Lling0000/Vibe_coding_guide/tree/5fea8fc17f2058132c27eb9bf0eacb0abbb3ba5e)。原包将前两者正文标记为 CC BY-SA 4.0，后者为 CC BY 4.0。合并包保留逐篇署名、清洗说明及附带许可文件。第三方引用与代码示例的权利尚未逐项核实，公开再分发前请复核。

原文来自 [Kubernetes 文档仓库的固定提交](https://github.com/kubernetes/website/tree/d98f6e666d53d38bdc17a7b6453db18933d8bda9/content/zh-cn/docs)，署名 Kubernetes 文档贡献者（含中文本地化贡献者），沿用 [CC BY 4.0](https://github.com/kubernetes/website/blob/d98f6e666d53d38bdc17a7b6453db18933d8bda9/LICENSE)。正文移除了部分站点元数据、注释和图片展示标记，转换了部分 Hugo 标记。逐篇来源、改动说明与许可全文见包内 `SOURCES.md`、`manifest.json`、`licenses/`。项目代码的 MIT 许可不覆盖第三方文档。

[质量与检索实测](quality.md) · [测试中心使用说明](../docs/guide.md#内置数据集)
