"""界面冒烟测试：窗口能正常创建、三个页签齐全（不依赖真实桌面和本机撤销记录）。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from rename_tool import ui  # noqa: E402


def test_main_window_constructs(tmp_path, monkeypatch):
    monkeypatch.setattr(ui, "app_data_dir", lambda: tmp_path / "data")
    app = QApplication.instance() or QApplication([])
    window = ui.MainWindow()
    try:
        assert window.tabs.count() == 3
        assert window.rename_button.isEnabled() is False
        assert window.dup_button.isEnabled() is False
        assert window.undo_button.isEnabled() is False
        assert window.dup_choose_button.isEnabled() is True
    finally:
        window.close()
        app.processEvents()
