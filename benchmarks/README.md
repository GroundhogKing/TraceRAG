# TraceRAG-Bench Lite v1.0

[数据包](TraceRAG-Bench-Lite-v1.0.zip)包含 20 篇 Kubernetes 中文文档、140 个片段和 200 道已标注问题。应用会自动识别此 ZIP，无需解压。

在「测试中心 → 内置数据集」选择快速 20、标准 100 或完整 200 题，点击「加载数据集」即可新建检索测试。三种规模共用独立的 20 篇文档，个人资料库不参与内置测试。普通 JSON 导入不会创建基准索引。

## 来源与许可

原文来自 [Kubernetes 文档仓库的固定提交](https://github.com/kubernetes/website/tree/d98f6e666d53d38bdc17a7b6453db18933d8bda9/content/zh-cn/docs)，署名 Kubernetes 文档贡献者（含中文本地化贡献者），沿用 [CC BY 4.0](https://github.com/kubernetes/website/blob/d98f6e666d53d38bdc17a7b6453db18933d8bda9/LICENSE)。正文移除了部分站点元数据、注释和图片展示标记，转换了部分 Hugo 标记。逐篇来源、改动说明与许可全文见包内 `SOURCES.md`、`manifest.json`、`licenses/`。项目代码的 MIT 许可不覆盖第三方文档。

[质量与检索实测](quality.md) · [测试中心使用说明](../docs/guide.md#内置数据集)
