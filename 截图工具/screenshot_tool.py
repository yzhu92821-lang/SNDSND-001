# -*- coding: utf-8 -*-
"""截图工具：Ctrl+Shift+A 全局唤起，框选 + 矩形/画笔/文字标注，保存到桌面「截图」文件夹或复制到剪贴板。"""

import ctypes
import ctypes.wintypes as wt
import os
import sys
from datetime import datetime
from pathlib import Path

# 关闭 Qt 高 DPI 缩放，让屏幕坐标与截图像素 1:1 对应，多屏/缩放下也不会截歪
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
os.environ.setdefault("QT_SCALE_FACTOR", "1")

from PySide6.QtCore import (Qt, QRect, QPoint, QSize, QTimer, QUrl, Signal, QObject,
                            QAbstractNativeEventFilter, QStandardPaths)
from PySide6.QtGui import (QPainter, QColor, QPixmap, QPen, QIcon, QAction, QFont,
                           QFontMetrics, QPainterPath, QImage, QGuiApplication,
                           QDesktopServices)
from PySide6.QtWidgets import (QApplication, QWidget, QSystemTrayIcon, QMenu,
                               QHBoxLayout, QPushButton, QInputDialog)
from PySide6.QtNetwork import QLocalServer, QLocalSocket

# 单实例标识：第二次启动时通过它通知已运行的实例弹出截图，而不是再起一个进程
SERVER_NAME = "jiaoyi_screenshot_tool_v1"

HOTKEY_ID = 0x51A7
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_A = 0x41

COLORS = ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff"]
TOOLS = [("rect", "▭ 矩形"), ("pen", "✏ 画笔"), ("text", "字 文字")]


def make_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0a84ff"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    f = QFont()
    f.setPixelSize(32)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(pix.rect(), Qt.AlignCenter, "截")
    p.end()
    return QIcon(pix)


def screenshot_dir():
    desk = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
    if not desk:
        desk = str(Path.home() / "Desktop")
    d = Path(desk) / "截图"
    d.mkdir(parents=True, exist_ok=True)
    return d


def grab_virtual_desktop():
    """抓取所有屏幕并拼接成一张大图，返回 (大图, 联合区域)。"""
    rect = QRect()
    for s in QGuiApplication.screens():
        rect = rect.united(s.geometry())
    pix = QPixmap(rect.size())
    pix.fill(Qt.black)
    p = QPainter(pix)
    for s in QGuiApplication.screens():
        g = s.geometry()
        sp = s.grabWindow(0)
        p.drawPixmap(g.topLeft() - rect.topLeft(), sp)
    p.end()
    return pix, rect


class SnipOverlay(QWidget):
    """全屏覆盖的框选窗口：在截图上盖一层暗色遮罩，拖出亮区即为选区。"""

    def __init__(self, tray_app):
        super().__init__()
        self.tray_app = tray_app
        self.bg, rect = grab_virtual_desktop()
        self.setGeometry(rect)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)

        self.selection = None      # 当前选区 QRect 或 None
        self.selecting = False     # 正在拖拽框选
        self.moving = False        # 正在拖动已有选区
        self.origin = QPoint()
        self.move_offset = QPoint()
        self.anno_origin = QPoint()
        self.tool = "select"       # select / rect / pen / text
        self.color = COLORS[0]
        self.annotations = []      # 已完成的标注
        self.current_anno = None   # 正在画的标注
        self.toolbar = None
        self.tool_buttons = {}
        self.color_buttons = {}

    # ---------- 绘制 ----------

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.bg)
        p.fillRect(self.rect(), QColor(0, 0, 0, 100))
        if self.selection:
            # 选区内恢复亮度 + 虚线边框
            p.drawPixmap(self.selection, self.bg, self.selection)
            p.setPen(QPen(QColor("#0a84ff"), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.selection)
        if self.selection:
            p.save()
            p.setClipRect(self.selection)
            self.draw_annotations(p)
            p.restore()
            self._draw_size_label(p)
        else:
            self._draw_hint(p)
        p.end()

    def draw_annotations(self, p):
        for a in self.annotations:
            self._draw_one(p, a)
        if self.current_anno:
            self._draw_one(p, self.current_anno)

    def _draw_one(self, p, a):
        kind = a[0]
        if kind == "rect":
            _, r, color = a
            p.setPen(QPen(QColor(color), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
        elif kind == "pen":
            _, path, color = a
            p.setPen(QPen(QColor(color), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        elif kind == "text":
            _, pos, text, color = a
            p.setPen(QColor(color))
            f = QFont()
            f.setPixelSize(18)
            f.setBold(True)
            p.setFont(f)
            p.drawText(pos, text)

    def _draw_size_label(self, p):
        label = f"{self.selection.width()} × {self.selection.height()}"
        f = QFont()
        f.setPixelSize(13)
        p.setFont(f)
        tr = QFontMetrics(f).boundingRect(label).adjusted(-8, -4, 8, 4)
        tr.moveBottomLeft(QPoint(self.selection.left(), self.selection.top() - 6))
        if tr.top() < 0:
            tr.moveTopLeft(QPoint(self.selection.left(), self.selection.bottom() + 6))
        p.fillRect(tr, QColor(0, 0, 0, 180))
        p.setPen(Qt.white)
        p.drawText(tr, Qt.AlignCenter, label)

    def _draw_hint(self, p):
        hint = "按住鼠标左键拖拽框选截图区域，ESC 取消"
        f = QFont()
        f.setPixelSize(16)
        p.setFont(f)
        tr = QFontMetrics(f).boundingRect(hint).adjusted(-16, -8, 16, 8)
        tr.moveCenter(QPoint(self.rect().center().x(), 60))
        p.fillRect(tr, QColor(0, 0, 0, 170))
        p.setPen(Qt.white)
        p.drawText(tr, Qt.AlignCenter, hint)

    # ---------- 鼠标 ----------

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            if self.selection:
                self.reset_selection()
            else:
                self.close()
            return
        if e.button() != Qt.LeftButton:
            return
        self.setFocus()
        pos = e.position().toPoint()
        # 标注工具：在选区内按下开始画
        if self.tool in ("rect", "pen", "text") and self.selection and self.selection.contains(pos):
            if self.tool == "rect":
                self.anno_origin = pos
                self.current_anno = ("rect", QRect(pos, QSize(1, 1)), self.color)
            elif self.tool == "pen":
                self.current_anno = ("pen", QPainterPath(pos), self.color)
            else:
                text, ok = QInputDialog.getText(self, "添加文字", "输入标注文字：")
                if ok and text.strip():
                    self.annotations.append(("text", pos + QPoint(2, 18), text.strip(), self.color))
                self.setFocus()
            self.update()
            return
        # 已有选区且点在选区内：拖动移动选区
        if self.selection and self.selection.contains(pos):
            self.moving = True
            self.move_offset = pos - self.selection.topLeft()
            self._hide_toolbar()
        else:
            self.selecting = True
            self.origin = pos
            self.selection = QRect(pos, QSize(1, 1))
            self._hide_toolbar()
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        if not (e.buttons() & Qt.LeftButton):
            if self.tool == "select" and self.selection and self.selection.contains(pos):
                self.setCursor(Qt.SizeAllCursor)
            else:
                self.setCursor(Qt.CrossCursor)
            return
        if self.selecting:
            self.selection = QRect(self.origin, pos).normalized()
        elif self.moving:
            tl = pos - self.move_offset
            tl.setX(max(0, min(tl.x(), self.width() - self.selection.width())))
            tl.setY(max(0, min(tl.y(), self.height() - self.selection.height())))
            self.selection.moveTopLeft(tl)
        elif self.current_anno:
            if self.current_anno[0] == "rect":
                self.current_anno = ("rect", QRect(self.anno_origin, pos).normalized(), self.color)
            elif self.current_anno[0] == "pen":
                self.current_anno[1].lineTo(pos)
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self.selecting:
            self.selecting = False
            if self.selection.width() < 5 or self.selection.height() < 5:
                self.selection = None
            else:
                self._show_toolbar()
        elif self.moving:
            self.moving = False
            self._show_toolbar()
        elif self.current_anno:
            if self.current_anno[0] == "rect":
                r = self.current_anno[1]
                if r.width() >= 3 and r.height() >= 3:
                    self.annotations.append(self.current_anno)
            elif self.current_anno[0] == "pen":
                self.annotations.append(self.current_anno)
            self.current_anno = None
        self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()

    # ---------- 工具条 ----------

    def _build_toolbar(self):
        bar = QWidget(self)
        bar.setObjectName("bar")
        bar.setStyleSheet(
            "QWidget#bar{background:rgba(32,32,32,235);border-radius:6px;}"
            "QPushButton{color:#eee;background:transparent;border:none;padding:6px 9px;font-size:14px;}"
            "QPushButton:hover{background:rgba(255,255,255,40);border-radius:4px;}"
            "QPushButton:checked{background:#0a84ff;border-radius:4px;}"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)
        for name, label in TOOLS:
            b = QPushButton(label, bar)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, n=name: self.set_tool(n))
            lay.addWidget(b)
            self.tool_buttons[name] = b
        lay.addSpacing(10)
        for c in COLORS:
            b = QPushButton(bar)
            b.setFixedSize(22, 22)
            b.clicked.connect(lambda _=False, col=c: self.set_color(col))
            lay.addWidget(b)
            self.color_buttons[c] = b
        self._refresh_color_buttons()
        lay.addSpacing(10)
        undo_b = QPushButton("撤销", bar)
        undo_b.clicked.connect(self.undo)
        lay.addWidget(undo_b)
        lay.addSpacing(10)
        copy_b = QPushButton("复制", bar)
        copy_b.clicked.connect(self.finish_copy)
        save_b = QPushButton("保存", bar)
        save_b.setStyleSheet(
            "QPushButton{background:#0a84ff;border-radius:4px;color:white;padding:6px 12px;font-size:14px;}"
            "QPushButton:hover{background:#2a94ff;}")
        save_b.clicked.connect(self.finish_save)
        cancel_b = QPushButton("取消", bar)
        cancel_b.clicked.connect(self.close)
        lay.addWidget(copy_b)
        lay.addWidget(save_b)
        lay.addWidget(cancel_b)
        bar.adjustSize()
        bar.hide()
        self.toolbar = bar

    def _show_toolbar(self):
        if self.toolbar is None:
            self._build_toolbar()
        bar = self.toolbar
        x = self.selection.left()
        y = self.selection.bottom() + 8
        if y + bar.height() > self.height() - 4:
            y = self.selection.top() - bar.height() - 8
            if y < 4:
                y = self.selection.bottom() - bar.height() - 6
        if x + bar.width() > self.width() - 4:
            x = self.width() - bar.width() - 4
        bar.move(max(4, x), y)
        bar.show()
        bar.raise_()

    def _hide_toolbar(self):
        if self.toolbar is not None:
            self.toolbar.hide()

    # ---------- 工具与颜色 ----------

    def set_tool(self, name):
        self.tool = "select" if self.tool == name else name
        for n, b in self.tool_buttons.items():
            b.setChecked(n == self.tool)
        self.setFocus()

    def set_color(self, c):
        self.color = c
        self._refresh_color_buttons()
        self.setFocus()

    def _refresh_color_buttons(self):
        for c, b in self.color_buttons.items():
            border = "2px solid white" if c == self.color else "1px solid #666"
            b.setStyleSheet(f"QPushButton{{background:{c};border:{border};border-radius:4px;}}")

    def undo(self):
        if self.annotations:
            self.annotations.pop()
            self.update()
        self.setFocus()

    def reset_selection(self):
        self.selection = None
        self.annotations = []
        self.current_anno = None
        self.tool = "select"
        for b in self.tool_buttons.values():
            b.setChecked(False)
        self._hide_toolbar()
        self.update()

    # ---------- 输出 ----------

    def render_result(self):
        """把选区图像和标注合成出最终图片。"""
        if not self.selection:
            return QImage()
        img = self.bg.copy(self.selection).toImage().convertToFormat(QImage.Format_ARGB32)
        p = QPainter(img)
        p.translate(-self.selection.topLeft())
        p.setClipRect(self.selection)
        self.draw_annotations(p)
        p.end()
        return img

    def finish_save(self):
        img = self.render_result()
        path = screenshot_dir() / f"截图_{datetime.now():%Y%m%d_%H%M%S}.png"
        img.save(str(path), "PNG")
        if self.tray_app:
            self.tray_app.notify("截图已保存", str(path))
        self.close()

    def finish_copy(self):
        QGuiApplication.clipboard().setImage(self.render_result())
        if self.tray_app:
            self.tray_app.notify("已复制", "截图在剪贴板里，可直接粘贴到微信/QQ")
        self.close()


class HotkeyFilter(QObject, QAbstractNativeEventFilter):
    """监听 Windows 全局热键 WM_HOTKEY 消息。"""
    triggered = Signal()

    def nativeEventFilter(self, eventType, message):
        try:
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.triggered.emit()
        except Exception:
            pass
        return False, 0


class TrayApp(QObject):
    """托盘驻留：负责热键、托盘菜单和唤起框选窗口。"""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.overlay = None
        # 连续截屏状态
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._capture_once)
        self.seq = 0
        self.batch_dir = None
        self.tray = QSystemTrayIcon(make_icon(), app)
        self.tray.setToolTip("截图工具 (Ctrl+Shift+A)")

        menu = QMenu()
        act_snip = QAction("截图 (Ctrl+Shift+A)", menu)
        act_snip.triggered.connect(self.start_snip)
        menu.addAction(act_snip)

        timed_menu = menu.addMenu("连续截屏（全屏）")
        for sec in (2, 5, 10, 30, 60):
            a = QAction(f"每 {sec} 秒一张", timed_menu)
            a.triggered.connect(lambda _=False, s=sec: self.start_timed(s))
            timed_menu.addAction(a)
        act_custom = QAction("自定义间隔…", timed_menu)
        act_custom.triggered.connect(self.choose_custom_interval)
        timed_menu.addAction(act_custom)

        self.act_stop_timed = QAction("停止连续截屏", menu)
        self.act_stop_timed.triggered.connect(self.stop_timed)
        self.act_stop_timed.setEnabled(False)
        menu.addAction(self.act_stop_timed)

        act_open = QAction("打开截图文件夹", menu)
        act_open.triggered.connect(self.open_folder)
        menu.addAction(act_open)
        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        self.hotkey_filter = HotkeyFilter()
        self.hotkey_filter.triggered.connect(self.start_snip)
        app.installNativeEventFilter(self.hotkey_filter)
        ok = ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT, VK_A)
        if ok:
            self.notify("截图工具已启动", "随时按 Ctrl+Shift+A 开始截图")
        else:
            self.notify("截图工具已启动", "热键被其他软件占用，请右键右下角托盘图标截图")

    def notify(self, title, text):
        self.tray.showMessage(title, text, QSystemTrayIcon.Information, 2500)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.start_snip()

    def start_snip(self):
        # 延迟一点点再抓屏，避免把托盘菜单/气泡截进去
        QTimer.singleShot(200, self._do_snip)

    def _do_snip(self):
        if self.timer.isActive():
            self.stop_timed()  # 手动框选优先，避免截到变暗的屏幕
        if self.overlay is not None:
            try:
                self.overlay.close()
            except RuntimeError:
                pass
            self.overlay = None
        ov = SnipOverlay(self)
        ov.destroyed.connect(lambda: setattr(self, "overlay", None))
        self.overlay = ov
        ov.show()
        ov.activateWindow()
        ov.setFocus()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(screenshot_dir())))

    # ---------- 连续截屏 ----------

    def choose_custom_interval(self):
        sec, ok = QInputDialog.getInt(None, "自定义间隔", "每隔多少秒截一张全屏（1-3600）：",
                                      5, 1, 3600, 1, flags=Qt.WindowStaysOnTopHint)
        if ok:
            self.start_timed(sec)

    def start_timed(self, interval_sec):
        if self.timer.isActive():
            self.stop_timed(notify=False)
        self.batch_dir = screenshot_dir() / f"连续截屏_{datetime.now():%Y%m%d_%H%M%S}"
        self.batch_dir.mkdir(parents=True, exist_ok=True)
        self.seq = 0
        self._capture_once()  # 立即先截第一张
        self.timer.start(interval_sec * 1000)
        self.act_stop_timed.setEnabled(True)
        self.notify("连续截屏已开始", f"每 {interval_sec} 秒截一张全屏，存到「{self.batch_dir.name}」文件夹")

    def stop_timed(self, notify=True):
        if not self.timer.isActive():
            return
        self.timer.stop()
        self.act_stop_timed.setEnabled(False)
        if notify:
            self.notify("连续截屏已停止", f"共截了 {self.seq} 张，在 桌面\\截图\\{self.batch_dir.name}")

    def _capture_once(self):
        pix, _ = grab_virtual_desktop()
        if pix.isNull():
            return
        self.seq += 1
        pix.toImage().save(str(self.batch_dir / f"{self.seq:04d}.png"), "PNG")

    def quit(self):
        self.timer.stop()
        ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
        self.tray.hide()
        self.app.quit()


class SingleInstance(QObject):
    """保证只运行一个实例：已是第二个进程时，通知第一个进程截图后自己退出。"""
    snip_requested = Signal()

    def __init__(self):
        super().__init__()
        self.server = None

    def try_become_primary(self):
        # 先尝试连接已运行的实例
        sock = QLocalSocket()
        sock.connectToServer(SERVER_NAME)
        if sock.waitForConnected(300):
            sock.write(b"snip")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()
            return False
        # 没有实例在跑，自己当主实例
        QLocalServer.removeServer(SERVER_NAME)  # 清理上次异常退出留下的残留
        self.server = QLocalServer(self)
        self.server.listen(SERVER_NAME)
        self.server.newConnection.connect(self._on_connection)
        return True

    def _on_connection(self):
        conn = self.server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(lambda c=conn: self._on_read(c))

    def _on_read(self, conn):
        data = bytes(conn.readAll())
        conn.disconnectFromServer()
        if b"snip" in data:
            self.snip_requested.emit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    single = SingleInstance()
    if not single.try_become_primary():
        return  # 已有实例在运行，已通知它弹出截图，本进程直接退出
    tray = TrayApp(app)
    single.snip_requested.connect(tray.start_snip)
    # 启动后立刻弹一次截图，让用户明确看到程序已运行
    QTimer.singleShot(350, tray.start_snip)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
