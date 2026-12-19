from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from .llm import AppConfig, PROVIDERS, WorkspaceError
from .widgets import SelectBox, button, label, panel


class ProviderDialog(QDialog):
    def __init__(self, parent, profiles, active, worker_type, vision=False):
        super().__init__(parent)
        self.profiles = profiles
        self.worker_type = worker_type
        self.worker = None
        self.setWindowTitle("视觉分析" if vision else "模型设置")
        self.setFixedWidth(530)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(label("图片转文字" if vision else "模型问答", "title"))
        note = ("选择支持图片输入的模型并填写模型 ID。导入时将另行确认图片发送。"
                "此设置仅本次运行有效，与问答模型独立。测试连接只验证文本响应。") if vision else (
                "重启后沿用所选模式。查询规划和回答生成共用以下接口。切换服务商后，当前问题、命中片段及同一范围内最近三轮对话可能发送到新地址。")
        layout.addWidget(label(note, "muted", True))
        card = panel("card")
        box = QVBoxLayout(card)
        box.setSpacing(8)
        box.setContentsMargins(16, 14, 16, 14)
        self.provider = SelectBox("spark")
        for code, preset in PROVIDERS.items():
            self.provider.addItem(preset.name, code)
        self.provider.setCurrentIndex(self.provider.findData(active))
        self.model = QLineEdit()
        self.model.setPlaceholderText("填写服务商提供的模型 ID")
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://example.com/v1")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        for title, widget in (("服务商", self.provider), ("模型 ID", self.model),
                              ("API Base URL  ·  Chat Completions 兼容", self.url),
                              ("API Key  ·  临时密钥仅本次运行有效", self.key)):
            box.addWidget(label(title, "section"))
            widget.setAccessibleName(title)
            box.addWidget(widget)
        self.streaming = None
        if not vision:
            self.streaming = QCheckBox("流式输出（仅聊天回答）")
            self.streaming.setChecked(profiles[active].streaming)
            box.addWidget(self.streaming)
        layout.addWidget(card)
        self.status = label("", "notice", True)
        self.status.setMinimumHeight(38)
        layout.addWidget(self.status)
        layout.addWidget(label("测试连接仅发送「请只回复 OK」，可能产生少量费用。", "fine"))
        row = QHBoxLayout()
        self.local = button("仅本地 OCR" if vision else "本地检索", "search")
        self.test = button("测试连接")
        self.apply = button("启用视觉分析" if vision else "启用模型问答", "spark", "primary")
        row.addWidget(self.local)
        row.addStretch()
        row.addWidget(self.test)
        row.addWidget(self.apply)
        layout.addLayout(row)
        self.local.clicked.connect(lambda: self.done(1))
        self.apply.clicked.connect(lambda: self.done(2))
        self.test.clicked.connect(self.probe)
        self.provider.currentIndexChanged.connect(self.select_provider)
        self.url.textChanged.connect(self.reset_key)
        self.model.textChanged.connect(self.validate)
        self.key.textChanged.connect(self.validate)
        self.select_provider()

    def select_provider(self):
        code = self.provider.currentData()
        self.profile = self.profiles.get(code) or AppConfig.load(code)
        self.model.setText(self.profile.model)
        self.url.setText(self.profile.url)
        self.url.setCursorPosition(0)
        self.reset_key()

    def reset_key(self):
        self.key.clear()
        self.saved_key = self.profile.api_key if self.url.text().strip().rstrip("/") == self.profile.url else ""
        hint = "已配置，留空沿用此地址的密钥" if self.saved_key else "请输入此地址对应的密钥"
        if not self.saved_key and self.profile.provider in ("custom", "ollama"):
            hint = "本机免鉴权服务可留空"
        self.key.setPlaceholderText(hint)
        self.validate()

    def config(self):
        return AppConfig(self.key.text().strip() or self.saved_key, self.model.text().strip(),
                         self.profile.provider, self.url.text().strip(),
                         streaming=self.streaming.isChecked() if self.streaming is not None else False)

    def validate(self):
        if not hasattr(self, "saved_key"):
            return
        cfg = self.config()
        valid = False
        try:
            if not self.url.text().strip():
                raise WorkspaceError("请填写接口根地址。")
            cfg.validate()
            valid = True
            self.status.setText("请确认接收资料的地址可信。更改地址后需重新填写密钥。")
        except WorkspaceError as exc:
            self.status.setText(str(exc))
        self.apply.setEnabled(valid)
        self.test.setEnabled(valid)

    def probe(self):
        cfg = self.config()
        self.status.setText("正在测试模型响应…")
        self.setEnabled(False)
        self.worker = self.worker_type(lambda: cfg.invoke([("human", "请只回复 OK")], timeout=20))
        self.worker.signals.success.connect(self.connected)
        self.worker.signals.failure.connect(self.finish)
        self.parent().pool.start(self.worker)

    def connected(self, _):
        self.finish("连接成功，模型已返回文本。")

    def finish(self, message):
        self.worker = None
        self.setEnabled(True)
        self.status.setText(message)

    def reject(self):
        if self.worker is None:
            super().reject()

