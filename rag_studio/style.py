STYLESHEET = """
QWidget { color: #21233c; font-family: 'Microsoft YaHei UI', 'Noto Sans CJK SC', 'Segoe UI'; font-size: 14px; }
QMainWindow, QDialog { background: #f7f8fc; }
QLabel { background: transparent; }
QFrame#sidebar { background: #fdfdff; border-right: 1px solid #e8e9f3; }
QFrame#rail { background: #fdfdff; border-left: 1px solid #e8e9f3; }
QFrame#header { background: #fdfdff; border-bottom: 1px solid #e8e9f3; }
QFrame#divider { background: #e9eaf3; }
QLabel#brand { font-size: 22px; font-weight: 700; color: #262143; }
QLabel#section { font-size: 12px; font-weight: 600; color: #73778d; }
QLabel#muted { color: #676b83; }
QLabel#fine { font-size: 12px; color: #686e86; }
QLabel#title { font-size: 24px; font-weight: 700; color: #21203a; }
QLabel#subhead { font-size: 16px; font-weight: 700; }
QLabel#welcomeTitle { color: #27214d; font-size: 26px; font-weight: 700; }
QLabel#sourceNumber { background: #efedff; color: #5543b9; border-radius: 7px; font-size: 11px; font-weight: 700; }
QLabel#initial { background: #f0ecff; color: #5848b7; border-radius: 13px; font-size: 13px; font-weight: 700; }
QLabel#docCount { font-size: 22px; color: #353056; font-weight: 700; }
QLabel#notice { font-size: 12px; color: #5b4aab; }
QLabel#modelName { color: #535871; font-size: 12px; }
QFrame#composer, QFrame#card, QFrame#assistantMessage, QFrame#fileRow {
    background: #fff; border: 1px solid #e5e6f1; border-radius: 14px;
}
QFrame#composer[active="true"] { border-color: #9c8be8; }
QFrame#userMessage { background: #ebe8fd; border: 1px solid #e6e1fd; border-radius: 14px; }
QFrame#metric { background: #f5f4fd; border: 1px solid #ece9fb; border-radius: 12px; }
QFrame#empty { background: #fafaff; border: 1px dashed #ddddef; border-radius: 14px; }
QFrame#sourceCard { background: #fff; border: 1px solid #e5e6f1; border-radius: 11px; }
QPushButton {
    background: #fff; border: 1px solid #e4e4f1; border-radius: 9px;
    padding: 8px 12px; font-size: 13px; font-weight: 600;
}
QPushButton:hover { background: #f4f1ff; border-color: #d9d0fa; color: #48359e; }
QPushButton:focus { border: 1px solid #9c8be8; }
QPushButton:pressed { background: #eae4ff; }
QPushButton:disabled { background: #f0f0f7; color: #797e92; border-color: #e8e9f2; }
QPushButton#primary, QPushButton#send { color: #fff; background: #5b47c4; border-color: #5b47c4; }
QPushButton#primary:hover, QPushButton#send:hover { background: #4c37b8; border-color: #4c37b8; }
QPushButton#primary:pressed, QPushButton#send:pressed { background: #402da1; }
QPushButton#primary:disabled, QPushButton#send:disabled { background: #aaa1d9; border-color: #aaa1d9; }
QPushButton#send { padding: 0; min-width: 38px; min-height: 37px; }
QPushButton#nav { background: transparent; border-color: transparent; text-align: left; color: #555974; padding: 9px 10px; }
QPushButton#nav:hover { background: #f3f0ff; color: #5642b5; }
QPushButton#nav:checked { background: #eeeafd; color: #4c38ad; }
QPushButton#nav:focus { border-color: #b5a7f0; }
QPushButton#tag { border-radius: 13px; padding: 5px 10px; color: #5342ad; background: #efecff; border: 1px solid #e9e3ff; font-size: 12px; }
QPushButton#tag:hover { background: #e8e1fc; }
QPushButton#tag:focus { border-color: #9c8be8; }
QPushButton#quiet { padding: 5px 9px; background: transparent; border-color: transparent; color: #5846b4; font-size: 12px; }
QPushButton#quiet:hover { background: #f0ecff; }
QPushButton#quiet:focus { border-color: #9c8be8; }
QPushButton#prompt { text-align: left; padding: 11px 10px; font-weight: 500; border: none; color: #43435f; font-size: 14px; }
QPushButton#prompt:hover { background: #f3f1ff; color: #503bb1; }
QScrollArea, QWidget#scrollBody { background: transparent; border: none; }
QPlainTextEdit#question, QTextBrowser#answer { border: none; background: transparent; color: #28283c; padding: 0; selection-background-color: #dcd3ff; }
QPlainTextEdit#excerpt { background: #fff; border: 1px solid #e5e6f1; border-radius: 10px; padding: 10px; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #cfcee2; border-radius: 3px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QLabel#featureHelp { color: #6854bf; background: #efedff; border-radius: 9px; font-size: 12px; font-weight: 700; }
QLabel#featureHelp:hover { color: white; background: #6954c8; }
QToolTip { color: #27213e; background: #f6f2ff; border: 1px solid #dcd2fb; padding: 5px; }
"""
STYLESHEET += """
QLineEdit, QComboBox, QAbstractSpinBox {
    background: #fff; border: 1px solid #e1e1ee; border-radius: 8px;
    padding: 7px 9px; font-size: 12px; selection-background-color: #6956ce;
}
QComboBox { font-size: 13px; padding: 0; border: none; }
QListView#selectMenu { background: white; border: 1px solid #e4e0f4; padding: 4px; outline: none; font-size: 13px; }
QListView#selectMenu::item { padding: 8px 10px; border-radius: 7px; color: #403956; }
QListView#selectMenu::item:hover { background: #f6f4ff; }
QListView#selectMenu::item:selected { background: #ede9ff; color: #533cb2; }
QAbstractSpinBox#stepper { border: 1px solid #e2def6; border-radius: 12px; padding: 0 34px;
    background: #f5f3ff; font-size: 15px; font-weight: 600; color: #392f75; }
QAbstractSpinBox#stepper:focus { border-color: #9b89ef; }
QAbstractSpinBox#stepper QLineEdit { border: none; padding: 0; background: transparent; color: #392f75; font-size: 15px; }
QPushButton#step { background: white; border: none; border-radius: 9px; padding: 0; }
QPushButton#step:hover { background: #e7e1ff; }
QPushButton#step:pressed { background: #d9d0ff; }
QPushButton#step:disabled { background: transparent; }
QLineEdit:focus, QComboBox:focus { border-color: #a694f0; }
QListWidget { background: transparent; border: none; outline: none; font-size: 13px; color: #575970; }
QListWidget::item { padding: 9px 6px; margin: 2px 0; border-radius: 8px; }
QListWidget::item:disabled { color: #81859c; }
QListWidget::item:hover { background: #f5f4fc; }
QListWidget::item:selected { background: #eeebff; color: #4d38ae; }
QMenu { background: white; padding: 5px; border: 1px solid #e5e4f3; }
QMenu::item { padding: 8px 22px; border-radius: 6px; }
QMenu::item:selected { background: #efedff; color: #503caa; }
"""

STYLESHEET += """
QPushButton#choice:checked { background: #5b47c4; color: white; border-color: #5b47c4; }
QProgressBar { border: none; background: #efedfa; border-radius: 2px; }
QProgressBar::chunk { background: #7964df; border-radius: 2px; }
"""

STYLESHEET += """
QTabWidget::pane { border: 1px solid #e4e2f5; background: #ffffff; border-radius: 10px; }
QTabBar::tab { border: none; color: #666a85; padding: 10px 17px; font-size: 13px; }
QTabBar::tab:selected { color: #5539b8; background: #eeeaff; border-radius: 8px; font-weight: 600; }
QTabBar::tab:hover { color: #5539b8; }
"""
