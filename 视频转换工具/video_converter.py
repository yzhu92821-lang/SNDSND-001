# -*- coding: utf-8 -*-
"""
视频格式转换工具

把视频/音频文件转换成常见格式（MP4、MKV、MOV、AVI、WebM、GIF、MP3、M4A、WAV），
支持批量转换、合并多个视频、调画质、调分辨率、提取音频。

转换引擎使用 FFmpeg，程序会自动在以下位置查找：
  1. 本工具目录/引擎/ffmpeg.exe
  2. 本工具目录/ffmpeg.exe
  3. 系统 PATH
找不到时，界面上会出现「一键安装引擎」按钮。
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:  # 预览窗口用 Pillow 把画面显示到界面上；缺失时预览会自动停用
    from PIL import Image, ImageTk
except Exception:  # pragma: no cover - 运行环境缺库时的保护
    Image = None
    ImageTk = None

def _app_dir() -> Path:
    """源码运行时是脚本目录；打包成 exe 后是 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = _app_dir()
ENGINE_DIR = APP_DIR / "引擎"
# 配置文件名带工具名，避免和其他工具放在同一文件夹时互相覆盖
CONFIG_PATH = APP_DIR / "视频转换工具-配置.json"

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v",
              ".mpg", ".mpeg", ".ts", ".rmvb", ".3gp", ".vob", ".mts"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".amr", ".opus"}

FONT = "Microsoft YaHei UI"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # 隐藏黑色命令行窗口


# --------------------------------------------------------------------------
# 转换引擎
# --------------------------------------------------------------------------

def find_ffmpeg() -> str | None:
    """按优先级查找 ffmpeg 可执行文件。"""
    candidates: list[Path] = []
    bundled = getattr(sys, "_MEIPASS", None)  # PyInstaller 单文件 exe 的解压目录
    if bundled:
        candidates.append(Path(bundled) / "引擎" / "ffmpeg.exe")
    candidates += [ENGINE_DIR / "ffmpeg.exe", APP_DIR / "ffmpeg.exe", ENGINE_DIR / "ffmpeg"]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # 如果机器上装过 imageio-ffmpeg，也能借用
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


def _extract_ffmpeg_from_wheel(wheel: Path) -> Path:
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".exe") and "ffmpeg" in n.lower()]
        if not names:
            raise RuntimeError("下载的安装包里没有找到 ffmpeg 程序")
        target = ENGINE_DIR / "ffmpeg.exe"
        with zf.open(names[0]) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    return target


def download_engine(log=print) -> Path:
    """下载并安装转换引擎（约 40MB）。"""
    tmp = Path(tempfile.mkdtemp(prefix="vconv_"))
    try:
        wheels = list(tmp.glob("*.whl"))
        if not wheels:
            attempts = [
                [sys.executable, "-m", "pip", "download", "imageio-ffmpeg", "--no-deps",
                 "-d", str(tmp), "-q", "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"],
                [sys.executable, "-m", "pip", "download", "imageio-ffmpeg", "--no-deps",
                 "-d", str(tmp), "-q"],
            ]
            for cmd in attempts:
                log("正在下载转换引擎，请稍候…（约 40MB）")
                try:
                    r = subprocess.run(cmd, capture_output=True, timeout=600,
                                       creationflags=NO_WINDOW)
                except Exception as exc:
                    log(f"下载失败：{exc}")
                    continue
                wheels = list(tmp.glob("*.whl"))
                if wheels:
                    break
                err = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
                log("下载未成功：" + (err[-1] if err else "网络不可用"))

        if not wheels:  # 最后尝试直接从 PyPI 拿文件
            import urllib.request

            log("改用备用地址下载…")
            meta = json.loads(urllib.request.urlopen(
                "https://pypi.org/pypi/imageio-ffmpeg/json", timeout=60).read().decode("utf-8"))
            url = next(u["url"] for u in meta["urls"] if "win_amd64" in u["filename"])
            wheel = tmp / Path(url).name
            urllib.request.urlretrieve(url, wheel)
            wheels = [wheel]

        log("正在解压安装转换引擎…")
        exe = _extract_ffmpeg_from_wheel(wheels[0])
        os.chmod(exe, 0o755)
        log("转换引擎安装完成")
        return exe
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# 媒体信息探测
# --------------------------------------------------------------------------

DUR_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
RES_RE = re.compile(r"[,\s](\d{2,5})x(\d{2,5})[\s,\[]")
VCODEC_RE = re.compile(r"Stream #\d+:\d+.*?:\s*Video:\s*([A-Za-z0-9_\-]+)")
ACODEC_RE = re.compile(r"Stream #\d+:\d+.*?:\s*Audio:\s*([A-Za-z0-9_\-]+)")
FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")


@dataclass
class MediaInfo:
    duration: float = 0.0
    width: int = 0
    height: int = 0
    vcodec: str = ""
    acodec: str = ""
    fps: float = 0.0

    @property
    def ok(self) -> bool:
        return self.duration > 0 or self.width > 0


def parse_probe_text(text: str) -> MediaInfo:
    info = MediaInfo()
    m = DUR_RE.search(text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    res = RES_RE.search(text)
    if res:
        info.width, info.height = int(res.group(1)), int(res.group(2))
    m = VCODEC_RE.search(text)
    if m:
        info.vcodec = m.group(1)
    m = ACODEC_RE.search(text)
    if m:
        info.acodec = m.group(1)
    for line in text.splitlines():
        if ": Video:" in line:
            fm = FPS_RE.search(line)
            if fm:
                info.fps = float(fm.group(1))
            break
    return info


def probe_media(ffmpeg: str, path: Path) -> MediaInfo:
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)],
                           capture_output=True, timeout=60, creationflags=NO_WINDOW)
        return parse_probe_text((r.stderr or b"").decode("utf-8", "replace"))
    except Exception:
        return MediaInfo()


# --------------------------------------------------------------------------
# 输出格式定义
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    key: str
    label: str
    ext: str
    kind: str          # video / gif / audio
    vcodec: str = ""
    acodec: str = ""


TARGETS: list[Target] = [
    Target("mp4",     "MP4 · H.264（最通用，推荐）", "mp4", "video", "libx264", "aac"),
    Target("mp4hevc", "MP4 · H.265（画质好、体积小）", "mp4", "video", "libx265", "aac"),
    Target("mkv",     "MKV · H.264（高清封装）", "mkv", "video", "libx264", "aac"),
    Target("mov",     "MOV · H.264（苹果设备）", "mov", "video", "libx264", "aac"),
    Target("avi",     "AVI · MPEG-4（老设备/老播放器）", "avi", "video", "mpeg4", "libmp3lame"),
    Target("webm",    "WebM · VP9（网页、浏览器）", "webm", "video", "libvpx-vp9", "libopus"),
    Target("gif",     "GIF 动图（没有声音）", "gif", "gif"),
    Target("mp3",     "MP3 音频（只提取声音）", "mp3", "audio", "", "libmp3lame"),
    Target("m4a",     "M4A 音频（AAC 音质好）", "m4a", "audio", "", "aac"),
    Target("wav",     "WAV 音频（无损、体积大）", "wav", "audio", "", "pcm_s16le"),
]
TARGET_BY_KEY = {t.key: t for t in TARGETS}

QUALITY_LABELS = {
    "copy": "原画质（不重新压缩，最快）",
    "high": "高质量（推荐）",
    "std": "标准",
    "small": "小体积",
}
QUALITY_ORDER = ["copy", "high", "std", "small"]

RESOLUTION_LABELS = {
    0: "保持原始尺寸",
    1080: "1080P（高清）",
    720: "720P（标清）",
    480: "480P（小文件）",
    360: "360P（手机流量）",
}

CRF = {
    "high":  {"libx264": 18, "libx265": 22, "libvpx-vp9": 30, "mpeg4": 3},
    "std":   {"libx264": 23, "libx265": 27, "libvpx-vp9": 34, "mpeg4": 5},
    "small": {"libx264": 28, "libx265": 31, "libvpx-vp9": 38, "mpeg4": 8},
}
AUDIO_BITRATE = {"high": 192, "std": 128, "small": 96}
GIF_FPS = {"high": 15, "std": 12, "small": 10}


def quality_choices(target: Target) -> list[str]:
    """不同格式支持的画质选项。"""
    if target.kind == "audio":
        return ["copy", "high", "std", "small"]
    if target.key == "webm" or target.kind == "gif":
        return ["high", "std", "small"]
    return ["copy", "high", "std", "small"]


def normalize_quality(target: Target, quality: str) -> str:
    allowed = quality_choices(target)
    return quality if quality in allowed else ("std" if "std" in allowed else allowed[0])


def can_copy_audio(target: Target, src_acodec: str) -> bool:
    """音轨能否直接复制（编码必须与目标容器兼容）。"""
    src_acodec = (src_acodec or "").lower()
    mapping = {
        "libmp3lame": {"mp3"},
        "aac": {"aac", "m4a"},
        "pcm_s16le": {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"},
    }
    return src_acodec in mapping.get(target.acodec, set())


def build_command(ffmpeg: str, src: Path, dst: Path, target: Target,
                  quality: str, src_height: int = 0, max_height: int = 0,
                  src_acodec: str = "", silent_audio: bool = False,
                  force_fps: float = 0.0, trim_start: float = 0.0,
                  trim_end: float = 0.0, brightness: float = 0.0,
                  contrast: float = 1.0, saturation: float = 1.0) -> list[str]:
    """拼出 ffmpeg 命令。

    max_height 为目标高度，0 表示保持原始尺寸；
    silent_audio 用于给没有声音的视频补一条静音音轨（合并时需要）；
    force_fps 用于把帧率统一（合并时需要）；
    trim_start/trim_end 为截取的时间范围（秒，0 表示不启用）；
    brightness/contrast/saturation 为画面调整（默认 0 / 1 / 1 表示不调整）。
    """
    quality = normalize_quality(target, quality)
    color_on = target.kind in ("video", "gif") and (
        abs(brightness) > 1e-6 or abs(contrast - 1.0) > 1e-6
        or abs(saturation - 1.0) > 1e-6)

    # 补静音音轨必须重新编码，不能走「原画质」复制
    if silent_audio and quality == "copy":
        quality = "high"
    # 「原画质」= 直接复制、不重新编码，因此无法同时修改分辨率或画面参数
    if quality == "copy" and max_height and src_height and src_height > max_height:
        quality = "high"
    if quality == "copy" and color_on:
        quality = "high"
    # 音轨编码与目标格式不兼容时，也不能直接复制
    if quality == "copy" and target.kind == "audio" and not can_copy_audio(target, src_acodec):
        quality = "high"

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if trim_start > 0:
        cmd += ["-ss", f"{trim_start:.3f}"]
    cmd += ["-i", str(src)]
    if silent_audio:
        cmd += ["-f", "lavfi", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100"]

    eq_filter = ""
    if color_on:
        eq_filter = (f"eq=brightness={brightness:.2f}:"
                     f"contrast={contrast:.2f}:saturation={saturation:.2f}")

    # 缩放：只缩小，不放大
    def scale_filter() -> str:
        if not max_height or not src_height or src_height <= max_height:
            return ""
        return f"scale=-2:{max_height}"

    if target.kind == "audio":
        if quality == "copy":
            cmd += ["-vn", "-c:a", "copy"]
        else:
            cmd += ["-vn", "-c:a", target.acodec]
            if target.acodec == "libmp3lame":
                cmd += ["-b:a", "192k" if quality == "high" else "128k" if quality == "std" else "96k"]
            elif target.acodec == "aac":
                cmd += ["-b:a", "192k" if quality == "high" else "128k" if quality == "std" else "96k"]
            elif target.acodec == "pcm_s16le":
                cmd += ["-ar", "44100"]
        if target.ext == "m4a":
            cmd += ["-movflags", "+faststart"]

    elif target.kind == "gif":
        height = max_height or GIF_HEIGHT_DEFAULT
        chain = f"fps={GIF_FPS.get(quality, 12)}"
        if src_height and src_height > height:
            chain += f",scale=-2:{height}:flags=lanczos"
        if eq_filter:
            chain = f"{eq_filter},{chain}"
        cmd += ["-filter_complex",
                f"[0:v]{chain},split[a][b];[a]palettegen=stats_mode=diff[p];"
                f"[b][p]paletteuse=dither=bayer:bayer_scale=3",
                "-loop", "0"]

    else:  # video
        if quality == "copy":
            cmd += ["-c", "copy"]
            if target.ext in ("mp4", "mov", "m4a"):
                cmd += ["-movflags", "+faststart"]
        else:
            vcodec = target.vcodec
            cmd += ["-c:v", vcodec]
            crf = CRF.get(quality, CRF["std"]).get(vcodec, 23)
            if vcodec in ("libx264", "libx265"):
                cmd += ["-crf", str(crf), "-preset", "medium"]
                if vcodec == "libx265":
                    cmd += ["-tag:v", "hvc1", "-x265-params", "log-level=error"]
            elif vcodec == "libvpx-vp9":
                cmd += ["-crf", str(crf), "-b:v", "0", "-row-mt", "1",
                        "-deadline", "good", "-cpu-used", "2"]
            elif vcodec == "mpeg4":
                cmd += ["-q:v", str(crf)]

            sf = scale_filter()
            filters = [f for f in (sf, eq_filter) if f]
            if filters:
                cmd += ["-vf", ",".join(filters)]

            if target.key in ("mp4", "mp4hevc", "mkv", "mov", "avi"):
                cmd += ["-pix_fmt", "yuv420p"]
            cmd += ["-c:a", target.acodec,
                    "-b:a", f"{AUDIO_BITRATE.get(quality, 128)}k"]

    if trim_end > trim_start and trim_end > 0:
        cmd += ["-t", f"{trim_end - trim_start:.3f}"]
    if silent_audio:
        cmd += ["-shortest"]
    if force_fps:
        cmd += ["-r", f"{force_fps:g}"]
    cmd += ["-progress", "pipe:1", "-nostats", str(dst)]
    return cmd


GIF_HEIGHT_DEFAULT = 360      # 未指定分辨率时，GIF 默认高度（避免生成超大动图）


def write_concat_list(paths: list[Path], list_file: Path) -> Path:
    """生成 ffmpeg 拼接用的清单文件。"""
    lines = []
    for p in paths:
        safe = str(p.resolve()).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{safe}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return list_file


def build_concat_copy_command(ffmpeg: str, list_file: Path, dst: Path,
                              target: Target) -> list[str]:
    """不重新编码，直接把多段视频接起来（要求各段规格一致）。"""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy"]
    if target.ext in ("mp4", "mov"):
        cmd += ["-movflags", "+faststart"]
    return cmd + ["-progress", "pipe:1", "-nostats", str(dst)]


def make_output_path(src: Path, out_dir: Path | None, ext: str,
                     suffix: str = "_转换") -> Path:
    folder = out_dir if out_dir else src.parent
    folder.mkdir(parents=True, exist_ok=True)
    base = src.stem + suffix
    candidate = folder / f"{base}.{ext}"
    n = 1
    while candidate.exists():
        candidate = folder / f"{base}({n}).{ext}"
        n += 1
    return candidate


TIME_RE = re.compile(r"^out_time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def parse_progress_line(line: str) -> float | None:
    m = TIME_RE.match(line.strip())
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def human_duration(seconds: float) -> str:
    if seconds <= 0:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def clock(seconds: float) -> str:
    """时间标签用：0 秒显示 00:00，而不是「—」。"""
    return human_duration(seconds) if seconds > 0 else "00:00"


def parse_time_input(text: str) -> float | None:
    """把「1:30」「01:02:03」或「90」解析成秒；空文本返回 0，格式错误返回 None。"""
    text = (text or "").strip()
    if not text:
        return 0.0
    parts = text.split(":")
    if len(parts) > 3:
        return None
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in nums):
        return None
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit in ("B", "KB") else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


# --------------------------------------------------------------------------
# 文件条目
# --------------------------------------------------------------------------

@dataclass
class Item:
    path: Path
    size: int
    info: MediaInfo = field(default_factory=MediaInfo)
    status: str = "读取信息…"
    done: bool = False
    failed: bool = False
    output: Path | None = None


# --------------------------------------------------------------------------
# 界面
# --------------------------------------------------------------------------

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.items: list[Item] = []
        self.events: queue.Queue = queue.Queue()
        self.ffmpeg = find_ffmpeg()
        self.worker: threading.Thread | None = None
        self.proc: subprocess.Popen | None = None
        self.stop_flag = False
        self.running = False
        self.log_lines: list[str] = []

        self._build_ui()
        self._load_config()
        self._refresh_engine_state()
        self.root.after(100, self._drain_events)
        threading.Thread(target=self._probe_worker, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------- 界面搭建 ----------------
    def _build_ui(self) -> None:
        self.root.title("视频格式转换工具")
        self.root.geometry("1000x760")
        self.root.minsize(860, 600)
        self.root.configure(bg="#f5f6f8")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=(FONT, 10))
        style.configure("TFrame", background="#f5f6f8")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("TLabel", background="#f5f6f8", foreground="#1f2328")
        style.configure("Card.TLabel", background="#ffffff")
        style.configure("Title.TLabel", font=(FONT, 16, "bold"), background="#f5f6f8")
        style.configure("Hint.TLabel", foreground="#6b7280", background="#f5f6f8")
        style.configure("Ok.TLabel", foreground="#12805c", background="#f5f6f8")
        style.configure("Warn.TLabel", foreground="#b42318", background="#f5f6f8")
        style.configure("TLabelframe", background="#ffffff", borderwidth=1, relief="solid")
        style.configure("TLabelframe.Label", background="#ffffff", foreground="#374151",
                        font=(FONT, 10, "bold"))
        style.configure("Treeview", rowheight=28, background="#ffffff",
                        fieldbackground="#ffffff", borderwidth=0, font=(FONT, 10))
        style.configure("Treeview.Heading", font=(FONT, 10, "bold"), background="#eef0f3")
        style.map("Treeview", background=[("selected", "#dbe7ff")],
                  foreground=[("selected", "#0b1a33")])
        style.configure("Accent.TButton", font=(FONT, 11, "bold"),
                        background="#2563eb", foreground="#ffffff", borderwidth=0, padding=(16, 4))
        style.map("Accent.TButton", background=[("active", "#1d4ed8"), ("disabled", "#9db8f0")])
        style.configure("Stop.TButton", font=(FONT, 11), padding=(12, 4))
        style.configure("TButton", padding=(10, 2))
        # 预览区按钮要挤在窄栏里，用小一号字和更小的内边距
        style.configure("Prev.TButton", font=(FONT, 9), padding=(3, 2))
        style.configure("TCombobox", padding=4)
        style.configure("Horizontal.TProgressbar", troughcolor="#e5e7eb",
                        background="#2563eb", borderwidth=0, thickness=10)

        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)

        # 顶部：标题 + 引擎状态
        head = ttk.Frame(outer)
        head.pack(fill="x")
        ttk.Label(head, text="视频格式转换", style="Title.TLabel").pack(side="left")
        ttk.Label(head, text="  批量转换 · 调画质 · 提取音频", style="Hint.TLabel").pack(
            side="left", pady=(6, 0))
        self.engine_btn = ttk.Button(head, text="一键安装转换引擎", command=self._install_engine)
        self.engine_lbl = ttk.Label(head, text="", style="Hint.TLabel")
        self.engine_lbl.pack(side="right", pady=(6, 0))

        # 文件列表卡片
        card = ttk.Frame(outer, style="Card.TFrame", padding=8)
        card.pack(fill="both", expand=True, pady=(6, 6))

        bar = ttk.Frame(card, style="Card.TFrame")
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="＋ 添加文件", command=self._add_files).pack(side="left")
        ttk.Button(bar, text="添加文件夹", command=self._add_folder).pack(side="left", padx=6)
        ttk.Button(bar, text="移除选中", command=self._remove_selected).pack(side="left")
        ttk.Button(bar, text="清空列表", command=self._clear).pack(side="left", padx=6)
        ttk.Button(bar, text="上移", width=5,
                   command=lambda: self._move_selected(-1)).pack(side="left")
        ttk.Button(bar, text="下移", width=5,
                   command=lambda: self._move_selected(1)).pack(side="left", padx=(4, 0))
        ttk.Button(bar, text="▶ 预览", command=self._open_preview).pack(
            side="left", padx=(12, 0))
        self.count_lbl = ttk.Label(bar, text="共 0 个文件", style="Card.TLabel")
        self.count_lbl.pack(side="right")
        self.merge_var = tk.BooleanVar(value=False)
        self.merge_chk = ttk.Checkbutton(bar, text="合并成一个视频",
                                         variable=self.merge_var,
                                         command=self._on_mode_change)
        self.merge_chk.pack(side="right", padx=(0, 14))

        # 打开预览时左列表占 2/3、右预览占 1/3，关闭时列表占满
        self.card_body = ttk.Frame(card, style="Card.TFrame")
        self.card_body.pack(fill="both", expand=True)
        self.card_body.columnconfigure(0, weight=1)
        self.card_body.rowconfigure(0, weight=1)
        table_wrap = ttk.Frame(self.card_body, style="Card.TFrame")
        table_wrap.grid(row=0, column=0, sticky="nsew")
        cols = ("name", "dur", "res", "size", "status")
        self.tree = ttk.Treeview(table_wrap, columns=cols, show="headings", selectmode="extended",
                                 height=5)
        for col, text, width, anchor in (
            ("name", "文件名", 430, "w"),
            ("dur", "时长", 90, "center"),
            ("res", "分辨率", 130, "center"),
            ("size", "大小", 100, "center"),
            ("status", "状态", 140, "center"),
        ):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor=anchor, stretch=(col == "name"))
        scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.tag_configure("failed", foreground="#b42318")
        self.tree.tag_configure("ok", foreground="#12805c")

        # 预览区：默认收起，点「▶ 预览」时出现在列表右边（各占一半）
        self.preview_host = ttk.Frame(self.card_body, style="Card.TFrame")
        self.preview_panel: "PreviewPanel | None" = None

        # 设置卡片
        settings = ttk.LabelFrame(outer, text=" 转换设置 ", padding=8)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=1)

        ttk.Label(settings, text="输出格式").grid(row=0, column=0, sticky="w", pady=3)
        self.fmt_var = tk.StringVar()
        self.fmt_box = ttk.Combobox(settings, textvariable=self.fmt_var, state="readonly",
                                    values=[t.label for t in TARGETS], width=30)
        self.fmt_box.grid(row=0, column=1, sticky="w", pady=3, padx=(8, 24))
        self.fmt_box.current(0)
        self.fmt_box.bind("<<ComboboxSelected>>", self._on_format_change)

        ttk.Label(settings, text="画质").grid(row=0, column=2, sticky="w", pady=3)
        self.quality_var = tk.StringVar()
        self.quality_box = ttk.Combobox(settings, textvariable=self.quality_var, state="readonly",
                                        values=[], width=26)
        self.quality_box.grid(row=0, column=3, sticky="w", pady=3, padx=(8, 0))

        ttk.Label(settings, text="分辨率").grid(row=1, column=0, sticky="w", pady=3)
        self.res_var = tk.StringVar()
        self.res_box = ttk.Combobox(settings, textvariable=self.res_var, state="readonly",
                                    values=list(RESOLUTION_LABELS.values()), width=30)
        self.res_box.grid(row=1, column=1, sticky="w", pady=3, padx=(8, 24))
        self.res_box.current(0)

        self.open_after = tk.BooleanVar(value=False)
        ttk.Checkbutton(settings, text="全部完成后打开输出文件夹",
                        variable=self.open_after).grid(row=1, column=2, columnspan=2,
                                                       sticky="w", pady=3)

        dir_row = ttk.Frame(settings)
        dir_row.grid(row=2, column=0, columnspan=4, sticky="ew", pady=3)
        dir_row.columnconfigure(3, weight=1)
        ttk.Label(dir_row, text="保存到").grid(row=0, column=0, sticky="w")
        self.same_dir = tk.BooleanVar(value=True)
        ttk.Radiobutton(dir_row, text="原文件所在文件夹", variable=self.same_dir,
                        value=True, command=self._on_dir_mode).grid(
            row=0, column=1, sticky="w", padx=(8, 14))
        ttk.Radiobutton(dir_row, text="指定文件夹", variable=self.same_dir, value=False,
                        command=self._on_dir_mode).grid(row=0, column=2, sticky="w")
        self.dir_var = tk.StringVar(value=str(Path.home() / "Videos"))
        self.dir_entry = ttk.Entry(dir_row, textvariable=self.dir_var, width=28)
        self.dir_entry.grid(row=0, column=3, sticky="ew", padx=8)
        self.dir_btn = ttk.Button(dir_row, text="浏览…", command=self._choose_dir)
        self.dir_btn.grid(row=0, column=4)

        # 剪切片段
        self.trim_on = tk.BooleanVar(value=False)
        trim_row = ttk.Frame(settings)
        trim_row.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        ttk.Checkbutton(trim_row, text="只截取一段", variable=self.trim_on,
                        command=self._on_trim_toggle).grid(row=0, column=0, sticky="w")
        ttk.Label(trim_row, text="从").grid(row=0, column=1, padx=(10, 4))
        self.trim_start_var = tk.StringVar(value="0:00")
        self.trim_start_entry = ttk.Entry(trim_row, textvariable=self.trim_start_var, width=9)
        self.trim_start_entry.grid(row=0, column=2)
        ttk.Label(trim_row, text="到").grid(row=0, column=3, padx=(10, 4))
        self.trim_end_var = tk.StringVar(value="")
        self.trim_end_entry = ttk.Entry(trim_row, textvariable=self.trim_end_var, width=9)
        self.trim_end_entry.grid(row=0, column=4)
        ttk.Label(trim_row, text="（格式 分:秒，如 1:30；结束留空=到结尾。对列表里每个视频都生效）",
                  style="Card.TLabel").grid(row=0, column=5, sticky="w", padx=(10, 0))
        self._on_trim_toggle()

        # 画面调整
        color_row = ttk.Frame(settings)
        color_row.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        ttk.Label(color_row, text="画面调整").grid(row=0, column=0, sticky="w")

        def add_slider(col: int, label: str, lo: int, hi: int, init: int):
            ttk.Label(color_row, text=label).grid(row=0, column=col, padx=(14, 4))
            var = tk.IntVar(value=init)
            scale = tk.Scale(color_row, variable=var, from_=lo, to=hi, orient="horizontal",
                             length=110, showvalue=False, resolution=1, highlightthickness=0)
            scale.grid(row=0, column=col + 1)
            val = ttk.Label(color_row, text=str(init), width=4, style="Card.TLabel")
            val.grid(row=0, column=col + 2, padx=(2, 0))
            var.trace_add("write", lambda *_: val.configure(text=str(var.get())))
            return var

        self.bright_var = add_slider(1, "亮度", -100, 100, 0)
        self.contrast_var = add_slider(4, "对比度", 0, 200, 100)
        self.satur_var = add_slider(7, "饱和度", 0, 300, 100)
        # 参数一改动就让预览区自动跟着变，不用再点「刷新效果」
        for var in (self.bright_var, self.contrast_var, self.satur_var,
                    self.trim_start_var, self.trim_end_var, self.trim_on):
            var.trace_add("write", lambda *_: self._preview_params_changed())
        ttk.Button(color_row, text="恢复默认", width=9,
                   command=self._reset_color).grid(row=0, column=10, padx=(14, 0))
        ttk.Label(color_row, text="100 = 原始画面", style="Card.TLabel").grid(
            row=0, column=11, padx=(10, 0))

        # 底部：进度与操作
        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(8, 0))
        prog = ttk.Frame(bottom)
        prog.pack(fill="x")
        prog.columnconfigure(1, weight=1)
        ttk.Label(prog, text="当前文件").grid(row=0, column=0, sticky="w")
        self.cur_bar = ttk.Progressbar(prog, maximum=100, value=0)
        self.cur_bar.grid(row=0, column=1, sticky="ew", padx=10, pady=3)
        ttk.Label(prog, text="总进度").grid(row=1, column=0, sticky="w")
        self.all_bar = ttk.Progressbar(prog, maximum=100, value=0)
        self.all_bar.grid(row=1, column=1, sticky="ew", padx=10, pady=3)
        self.pct_lbl = ttk.Label(prog, text="0%", width=6, anchor="e")
        self.pct_lbl.grid(row=0, column=2, rowspan=2, sticky="e")

        actions = ttk.Frame(bottom)
        actions.pack(fill="x", pady=(8, 0))
        self.start_btn = ttk.Button(actions, text="开始转换", style="Accent.TButton",
                                    command=self._start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(actions, text="停止", style="Stop.TButton",
                                   command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        ttk.Button(actions, text="打开输出文件夹",
                   command=self._open_output).pack(side="left")
        self.status_lbl = ttk.Label(actions, text="就绪", style="Hint.TLabel")
        self.status_lbl.pack(side="right")
        self.log_btn = ttk.Button(actions, text="显示日志", command=self._toggle_log)
        self.log_btn.pack(side="right", padx=10)

        # 运行日志：默认收起，出错时自动展开，避免占满屏幕
        self.log_frame = ttk.Frame(outer)
        self.log_box = tk.Text(self.log_frame, height=6, font=("Consolas", 9), bg="#0f172a",
                               fg="#cbd5e1", relief="flat", wrap="word", padx=10, pady=8)
        self.log_box.pack(fill="both", expand=True)
        self.log_box.configure(state="disabled")
        self.log_visible = False

        self._on_format_change()
        self._on_dir_mode()
        # 重排布局：底部按钮区优先分配空间，窗口不够高时只压缩列表/预览区，
        # 这样最大化或拖小窗口，底部「开始转换」都不会被裁掉
        card.pack_forget()
        settings.pack_forget()
        bottom.pack_forget()
        bottom.pack(side="bottom", fill="x", pady=(8, 0))
        settings.pack(side="bottom", fill="x", pady=(8, 0))
        card.pack(fill="both", expand=True, pady=(8, 0))
        self.root.update_idletasks()
        screen_h = self.root.winfo_screenheight()
        self.root.geometry(f"1000x{max(600, min(850, screen_h - 82))}")

    def _toggle_log(self) -> None:
        self.log_visible = not self.log_visible
        if self.log_visible:
            self.log_frame.pack(fill="x", pady=(10, 0))
            self.log_btn.configure(text="隐藏日志")
        else:
            self.log_frame.pack_forget()
            self.log_btn.configure(text="显示日志")

    # ---------------- 配置 ----------------
    def _load_config(self) -> None:
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
        keys = [t.key for t in TARGETS]
        if data.get("format") in keys:
            self.fmt_box.current(keys.index(data["format"]))
            self._on_format_change()
        if data.get("quality") in QUALITY_ORDER:
            labels = list(self.quality_box["values"])
            wanted = QUALITY_LABELS[data["quality"]]
            if wanted in labels:
                self.quality_box.current(labels.index(wanted))
        if data.get("resolution") in RESOLUTION_LABELS:
            self.res_box.current(list(RESOLUTION_LABELS).index(data["resolution"]))
        if data.get("out_dir") and not data.get("same_dir", True):
            self.dir_var.set(data["out_dir"])
            self.same_dir.set(False)
        if "open_after" in data:
            self.open_after.set(bool(data["open_after"]))
        if data.get("merge") and self.current_target().kind == "video":
            self.merge_var.set(True)
            self._on_mode_change()
        adj = data.get("adjust") or {}
        if adj:
            self.trim_on.set(bool(adj.get("trim_on", False)))
            self.trim_start_var.set(str(adj.get("trim_start", "0:00")))
            self.trim_end_var.set(str(adj.get("trim_end", "")))
            self.bright_var.set(int(adj.get("brightness", 0)))
            self.contrast_var.set(int(adj.get("contrast", 100)))
            self.satur_var.set(int(adj.get("saturation", 100)))
            self._on_trim_toggle()
        self._on_dir_mode()

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.write_text(json.dumps({
                "format": self.current_target().key,
                "quality": self.current_quality(),
                "resolution": self.current_resolution(),
                "same_dir": bool(self.same_dir.get()),
                "out_dir": self.dir_var.get().strip(),
                "open_after": bool(self.open_after.get()),
                "merge": bool(self.merge_var.get()),
                "adjust": {
                    "trim_on": bool(self.trim_on.get()),
                    "trim_start": self.trim_start_var.get(),
                    "trim_end": self.trim_end_var.get(),
                    "brightness": self.bright_var.get(),
                    "contrast": self.contrast_var.get(),
                    "saturation": self.satur_var.get(),
                },
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ---------------- 剪切与画面调整 ----------------
    def _on_trim_toggle(self) -> None:
        state = "normal" if self.trim_on.get() else "disabled"
        for entry in (self.trim_start_entry, self.trim_end_entry):
            entry.configure(state=state)

    def _reset_color(self) -> None:
        self.bright_var.set(0)
        self.contrast_var.set(100)
        self.satur_var.set(100)

    def peek_adjust(self) -> dict:
        """只读取当前剪切/调色参数，不校验、不弹窗（预览窗口用）。"""
        trim_on = bool(self.trim_on.get())
        start = (parse_time_input(self.trim_start_var.get()) or 0.0) if trim_on else 0.0
        end = (parse_time_input(self.trim_end_var.get()) or 0.0) if trim_on else 0.0
        if end and end <= start:
            end = 0.0
        return {"trim_start": start, "trim_end": end,
                "brightness": self.bright_var.get() / 100.0,
                "contrast": self.contrast_var.get() / 100.0,
                "saturation": self.satur_var.get() / 100.0}

    def current_adjust(self) -> dict:
        """读取剪切与画面参数；参数不合法时弹窗并返回 None。"""
        brightness = self.bright_var.get() / 100.0
        contrast = self.contrast_var.get() / 100.0
        saturation = self.satur_var.get() / 100.0
        trim_start = trim_end = 0.0
        if self.trim_on.get():
            trim_start = parse_time_input(self.trim_start_var.get())
            trim_end = parse_time_input(self.trim_end_var.get())
            if trim_start is None or trim_end is None:
                messagebox.showerror("时间格式不对",
                                     "请按「分:秒」填写，例如 0:30 或 1:30，也可以直接填秒数。")
                return None
            if trim_end and trim_end <= trim_start:
                messagebox.showerror("时间范围不对", "结束时间必须晚于开始时间。")
                return None
        return {"trim_start": trim_start, "trim_end": trim_end,
                "brightness": brightness, "contrast": contrast,
                "saturation": saturation}

    @staticmethod
    def adjust_duration(duration: float, adjust: dict) -> float:
        """截取片段后用于进度计算的实际时长。"""
        start, end = adjust["trim_start"], adjust["trim_end"]
        if end > start:
            return end - start
        if start > 0 and duration > start:
            return duration - start
        return duration

    # ---------------- 状态辅助 ----------------
    def current_target(self) -> Target:
        idx = self.fmt_box.current()
        return TARGETS[idx if idx >= 0 else 0]

    def current_quality(self) -> str:
        text = self.quality_var.get()
        rev = {v: k for k, v in QUALITY_LABELS.items()}
        return rev.get(text, "std")

    def current_resolution(self) -> int:
        text = self.res_var.get()
        rev = {v: k for k, v in RESOLUTION_LABELS.items()}
        return rev.get(text, 0)

    def output_dir(self) -> Path | None:
        if self.same_dir.get():
            return None
        text = self.dir_var.get().strip()
        return Path(text) if text else None

    def _on_format_change(self, _event=None) -> None:
        target = self.current_target()
        labels = [QUALITY_LABELS[q] for q in quality_choices(target)]
        prev = self.current_quality()
        self.quality_box.configure(values=labels)
        keys = quality_choices(target)
        default = prev if prev in keys else ("high" if "high" in keys else keys[0])
        self.quality_box.current(keys.index(default))
        self.res_box.configure(state="disabled" if target.kind == "audio" else "readonly")
        # 合并只支持视频格式（GIF、纯音频不做合并）
        if target.kind != "video":
            self.merge_var.set(False)
            self.merge_chk.configure(state="disabled")
        else:
            self.merge_chk.configure(state="normal")
        self._on_mode_change()
        self._on_dir_mode()

    def _on_mode_change(self) -> None:
        merge = self.merge_var.get() and self.current_target().kind == "video"
        self.start_btn.configure(text="开始合并" if merge else "开始转换")
        if merge:
            self.status_lbl.configure(text="合并模式：列表里的视频将按顺序拼成一个文件，可用上移/下移调顺序")

    def _move_selected(self, delta: int) -> None:
        if self.running:
            return
        sel = sorted((int(i) for i in self.tree.selection()))
        if not sel:
            self.status_lbl.configure(text="先在列表里选中要移动的文件")
            return
        order = sel if delta < 0 else list(reversed(sel))
        for idx in order:
            new = idx + delta
            if 0 <= new < len(self.items):
                self.items[idx], self.items[new] = self.items[new], self.items[idx]
        self._rebuild_rows()
        self.tree.selection_set([str(i) for i in sel])

    def _on_dir_mode(self) -> None:
        state = "disabled" if self.same_dir.get() else "normal"
        self.dir_entry.configure(state=state)
        self.dir_btn.configure(state=state)

    def _choose_dir(self) -> None:
        folder = filedialog.askdirectory(initialdir=self.dir_var.get() or str(Path.home()))
        if folder:
            self.dir_var.set(folder)

    def _refresh_engine_state(self) -> None:
        self.ffmpeg = find_ffmpeg()
        if self.ffmpeg:
            self.engine_lbl.configure(text="转换引擎：已就绪", style="Ok.TLabel")
            self.engine_btn.pack_forget()
        else:
            self.engine_lbl.configure(text="转换引擎：未安装", style="Warn.TLabel")
            self.engine_btn.pack(side="right", padx=10, pady=(6, 0))

    def _install_engine(self) -> None:
        self.engine_btn.configure(state="disabled")

        def work() -> None:
            try:
                download_engine(lambda m: self._post(("log", m)))
                self._post(("engine_ok", None))
            except Exception as exc:
                self._post(("log", f"引擎安装失败：{exc}"))
                self._post(("engine_fail", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    # ---------------- 文件管理 ----------------
    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="选择要转换的文件",
            filetypes=[("视频 / 音频文件", " ".join(f"*{e}" for e in sorted(VIDEO_EXTS | AUDIO_EXTS))),
                       ("所有文件", "*.*")])
        self._add_paths([Path(p) for p in paths])

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择包含视频的文件夹")
        if not folder:
            return
        exts = VIDEO_EXTS | AUDIO_EXTS
        found = [p for p in Path(folder).rglob("*") if p.is_file() and p.suffix.lower() in exts]
        if not found:
            messagebox.showinfo("提示", "这个文件夹里没有找到视频或音频文件。")
            return
        self._add_paths(found)

    def _add_paths(self, paths: list[Path]) -> None:
        existing = {str(i.path) for i in self.items}
        added = 0
        for p in paths:
            if not p.is_file() or str(p) in existing:
                continue
            item = Item(path=p, size=p.stat().st_size)
            self.items.append(item)
            self.tree.insert("", "end", iid=str(len(self.items) - 1),
                             values=(p.name, "…", "…", human_size(item.size), item.status))
            added += 1
        self._update_count()
        if added:
            # 导入新视频时清掉上一个视频的截取时间，避免误套用到新视频
            self.trim_on.set(False)
            self.trim_start_var.set("")
            self.trim_end_var.set("")
            self.status_lbl.configure(text=f"已添加 {added} 个文件")

    def _open_preview(self) -> None:
        """在列表下方打开预览区（选中哪个就预览哪个）。"""
        if Image is None or ImageTk is None:
            messagebox.showinfo("预览不可用", "当前环境缺少预览组件，转换功能不受影响。")
            return
        if not self.items:
            messagebox.showinfo("提示", "请先添加要预览的视频。")
            return
        selected = self.tree.selection()
        idx = int(selected[0]) if selected else 0
        if idx >= len(self.items):
            idx = 0
        item = self.items[idx]
        if not item.info.ok:
            messagebox.showinfo("提示", "还在读取这个文件的信息，请稍等一两秒再试。")
            return
        if not item.info.width:
            messagebox.showinfo("提示", "这是音频文件，没有画面可以预览。")
            return
        if self.preview_panel is not None:
            self.preview_panel.close()
        # 预览区左边界向右挪三分之一：左列表 2 份、右预览 1 份
        self.card_body.columnconfigure(0, weight=2, uniform="split")
        self.card_body.columnconfigure(1, weight=1, uniform="split")
        self.preview_host.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        # 列表宽度变了，按比例重排列宽
        for col, width in (("name", 250), ("dur", 76), ("res", 104),
                           ("size", 86), ("status", 94)):
            self.tree.column(col, width=width)
        self.status_lbl.configure(text="预览中")
        # 预览时把窗口尽量拉高，给画面留出空间（同时保证底部按钮不被任务栏挡住）
        want = min(760, self.root.winfo_screenheight() - 82)
        if self.root.winfo_height() < want:
            self.root.geometry(f"1000x{want}")
        self.preview_panel = PreviewPanel(self, item, self.preview_host)

    def _preview_params_changed(self) -> None:
        """剪切或调色参数变了：让预览区自动刷新。"""
        if self.preview_panel is not None:
            self.preview_panel.schedule_refresh()

    def _close_preview(self) -> None:
        if self.preview_panel is not None:
            self.preview_panel.close()

    def _remove_selected(self) -> None:
        if self.running:
            return
        selected = sorted((int(i) for i in self.tree.selection()), reverse=True)
        for idx in selected:
            self.tree.delete(str(idx))
            self.items[idx] = None  # type: ignore[assignment]
        if selected:
            self.items = [i for i in self.items if i is not None]
            self._rebuild_rows()
            self._close_preview()
        self._update_count()

    def _clear(self) -> None:
        if self.running:
            return
        self._close_preview()
        self.items.clear()
        self.tree.delete(*self.tree.get_children())
        self._update_count()
        self.status_lbl.configure(text="列表已清空")

    def _rebuild_rows(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for idx, item in enumerate(self.items):
            self.tree.insert("", "end", iid=str(idx),
                             values=(item.path.name, human_duration(item.info.duration),
                                     self._res_text(item), human_size(item.size), item.status),
                             tags=("failed",) if item.failed else
                                  (("ok",) if item.done else ()))

    def _res_text(self, item: Item) -> str:
        if item.info.width:
            return f"{item.info.width}×{item.info.height}"
        return "—"

    def _update_count(self) -> None:
        self.count_lbl.configure(text=f"共 {len(self.items)} 个文件")

    def _probe_worker(self) -> None:
        done: set[str] = set()
        while True:
            for item in list(self.items):
                if str(item.path) in done or item.info.ok:
                    continue
                done.add(str(item.path))
                if not self.ffmpeg:
                    item.status = "待转换"
                    self._post(("row", None))
                    continue
                info = probe_media(self.ffmpeg, item.path)
                item.info = info
                item.status = "待转换"
                self._post(("row", None))
            time.sleep(0.4)

    # ---------------- 转换 ----------------
    def _start(self) -> None:
        if self.running:
            return
        merge = self.merge_var.get() and self.current_target().kind == "video"
        jobs = list(self.items) if merge else [i for i in self.items if not i.done]
        if not jobs:
            messagebox.showinfo("提示", "请先添加要转换的文件。")
            return
        if merge and len(jobs) < 2:
            messagebox.showinfo("提示", "合并至少需要 2 个视频，请再添加几个。")
            return
        if not self.ffmpeg:
            if messagebox.askyesno("缺少转换引擎", "还没有安装转换引擎（约 40MB），现在自动安装吗？"):
                self._install_engine()
            return
        out_dir = self.output_dir()
        if out_dir:
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror("无法创建输出文件夹", str(exc))
                return

        self.running = True
        self.stop_flag = False
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.all_bar["value"] = 0
        self.cur_bar["value"] = 0
        # 界面控件只能在主线程读取，先把设置取出来再交给后台线程
        target = self.current_target()
        quality = self.current_quality()
        height = self.current_resolution()
        adjust = self.current_adjust()
        if adjust is None:
            self.running = False
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            return
        self._save_config()
        self._close_preview()  # 转换开始后就不再占用预览通道
        if merge:
            for item in jobs:
                item.status = "等待合并"
                item.done = item.failed = False
                item.output = None
            self._post(("row", None))
            self._log("──── 开始合并 ────")
            self._log(f"输出格式：{target.label}，共 {len(jobs)} 个视频")
            self.worker = threading.Thread(
                target=self._run_merge,
                args=(jobs, out_dir, target, quality, height, adjust), daemon=True)
        else:
            self._log("──── 开始转换 ────")
            self._log(f"输出格式：{target.label}")
            self.worker = threading.Thread(
                target=self._run_jobs,
                args=(jobs, out_dir, target, quality, height, adjust), daemon=True)
        self.worker.start()

    def _stop(self) -> None:
        self.stop_flag = True
        self.status_lbl.configure(text="正在停止…")
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass

    def _run_jobs(self, jobs: list[Item], out_dir: Path | None,
                  target: Target, quality: str, height: int,
                  adjust: dict | None = None) -> None:
        adjust = adjust or {}
        ok_count = fail_count = 0
        total = len(jobs)

        for pos, item in enumerate(jobs):
            if self.stop_flag:
                break
            self._post(("row_status", (item, "转换中…")))
            out_path = make_output_path(item.path, out_dir, target.ext)
            cmd = build_command(self.ffmpeg, item.path, out_path, target, quality,
                                item.info.height, height, item.info.acodec, **adjust)
            self._post(("log", f"[{pos + 1}/{total}] {item.path.name} → {out_path.name}"))

            success, err = self._exec(cmd, self.adjust_duration(item.info.duration, adjust),
                                      pos, total)
            if self.stop_flag:
                item.status = "已停止"
                self._post(("row", None))
                break

            if success and out_path.exists() and out_path.stat().st_size > 0:
                ok_count += 1
                item.done = True
                item.failed = False
                item.output = out_path
                size_text = human_size(out_path.stat().st_size)
                item.status = f"✓ 完成 {size_text}"
                self._post(("log", f"    完成：{out_path}（{size_text}）"))
            else:
                fail_count += 1
                item.failed = True
                item.done = True
                item.status = "✗ 失败"
                self._post(("log", f"    失败：{err or '未知原因'}"))
            self._post(("row", None))
            self._post(("all_progress", ((pos + 1) / total * 100, None)))

        if self.stop_flag:
            summary = f"已停止：完成 {ok_count} 个，失败 {fail_count} 个"
        else:
            summary = f"全部结束：成功 {ok_count} 个，失败 {fail_count} 个"
            if ok_count:
                summary = f"全部结束：成功 {ok_count} 个" + (f"，失败 {fail_count} 个" if fail_count else "")
        self._post(("finished", summary))

    def _run_merge(self, jobs: list[Item], out_dir: Path | None,
                   target: Target, quality: str, height: int,
                   adjust: dict | None = None) -> None:
        """把列表里的多个视频按顺序合成一个文件。"""
        adjust = adjust or {}
        trim_on = adjust.get("trim_start", 0) > 0 or (
            adjust.get("trim_end", 0) > adjust.get("trim_start", 0))
        color_on = (abs(adjust.get("brightness", 0)) > 1e-6
                    or abs(adjust.get("contrast", 1) - 1) > 1e-6
                    or abs(adjust.get("saturation", 1) - 1) > 1e-6)
        tmp_dir = Path(tempfile.mkdtemp(prefix="vconvmerge_"))
        list_file = tmp_dir / "list.txt"
        try:
            heights = [i.info.height for i in jobs if i.info.height]
            target_h = height or (max(heights) if heights else 0)
            fps = max([i.info.fps for i in jobs if i.info.fps] or [0])
            fps = min(fps, 60.0) if fps else 0.0
            total_dur = sum(i.info.duration for i in jobs)
            out_path = make_output_path(jobs[0].path, out_dir, target.ext, "_合并")
            self._post(("log", f"合并顺序：" + " → ".join(i.path.name for i in jobs)))
            self._post(("log", f"输出：{out_path.name}，分辨率 {target_h or '原始'}"))

            # 情况一：原画质 + 保持原尺寸 + 不截取不调色 → 直接拼接（最快、无损）
            if quality == "copy" and not height and not trim_on and not color_on:
                write_concat_list([i.path for i in jobs], list_file)
                self._post(("row_status", (jobs[0], "直接拼接…")))
                ok, err = self._exec(
                    build_concat_copy_command(self.ffmpeg, list_file, out_path, target),
                    total_dur, 0, 1)
                if ok and out_path.exists() and out_path.stat().st_size > 0:
                    self._finish_merge(jobs, out_path, "")
                    return
                if self.stop_flag:
                    self._finish_merge(jobs, None, "已停止")
                    return
                self._post(("log", "    直接拼接不适用（格式或尺寸不一致），改为先统一格式再合并"))
                if out_path.exists():
                    out_path.unlink()

            # 情况二：先把每段统一成同样的格式/尺寸/帧率，再拼接
            prepared: list[Path] = []
            n = len(jobs)
            reencode = quality if quality != "copy" else "high"
            for idx, item in enumerate(jobs):
                if self.stop_flag:
                    break
                part = tmp_dir / f"part{idx:03d}.{target.ext}"
                self._post(("row_status", (item, f"统一格式 {idx + 1}/{n}")))
                self._post(("log", f"[{idx + 1}/{n}] 处理 {item.path.name}"))
                cmd = build_command(self.ffmpeg, item.path, part, target, reencode,
                                    item.info.height, target_h, item.info.acodec,
                                    silent_audio=not item.info.acodec, force_fps=fps,
                                    **adjust)
                ok, err = self._exec(
                    cmd,
                    self.adjust_duration(item.info.duration or (total_dur / n if n else 0), adjust),
                    idx, n + 1)
                if self.stop_flag:
                    break
                if not ok or not part.exists() or part.stat().st_size == 0:
                    self._post(("log", f"    失败：{err or '未知原因'}"))
                    self._finish_merge(jobs, None, err or f"{item.path.name} 处理失败")
                    return
                prepared.append(part)

            if self.stop_flag:
                self._finish_merge(jobs, None, "已停止")
                return

            write_concat_list(prepared, list_file)
            self._post(("row_status", (jobs[0], "正在拼接…")))
            ok, err = self._exec(
                build_concat_copy_command(self.ffmpeg, list_file, out_path, target),
                total_dur, n, n + 1)
            if ok and out_path.exists() and out_path.stat().st_size > 0:
                self._finish_merge(jobs, out_path, "")
            else:
                if out_path.exists():
                    out_path.unlink()
                self._finish_merge(jobs, None, err or "拼接失败")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _finish_merge(self, jobs: list[Item], out_path: Path | None, error: str) -> None:
        if out_path:
            size_text = human_size(out_path.stat().st_size)
            for item in jobs:
                item.done = True
                item.failed = False
                item.output = out_path
                item.status = f"✓ 已合并 {size_text}"
            self._post(("row", None))
            self._post(("log", f"    合并完成：{out_path}（{size_text}）"))
            self._post(("finished",
                        f"合并完成：{len(jobs)} 段视频 → {out_path.name}（{size_text}）"))
        elif error == "已停止":
            for item in jobs:
                item.status = "已停止"
            self._post(("row", None))
            self._post(("finished", "已停止合并"))
        else:
            for item in jobs:
                item.failed = True
                item.status = "✗ 合并失败"
            self._post(("row", None))
            self._post(("log", f"    合并失败：{error}"))
            self._post(("finished", "合并失败，详情见日志"))

    def _exec(self, cmd: list[str], duration: float, pos: int, total: int) -> tuple[bool, str]:
        errors: list[str] = []
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=NO_WINDOW)
        except Exception as exc:
            return False, str(exc)

        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            if self.stop_flag:
                break
            sec = parse_progress_line(line)
            if sec is not None and duration > 0:
                pct = min(99.0, sec / duration * 100)
                self._post(("cur_progress", pct))
                self._post(("all_progress", ((pos + pct / 100) / total * 100, None)))
            elif line.strip() and not line.startswith(("out_time", "frame=", "fps=", "bitrate=",
                                                      "total_size=", "speed=", "progress=",
                                                      "stream_", "dup_frames", "drop_frames")):
                errors.append(line.strip())
                if len(errors) > 40:
                    errors.pop(0)

        code = self.proc.wait()
        self.proc = None
        return code == 0, " / ".join(errors[-3:]) if errors else ""

    # ---------------- 事件循环 ----------------
    def _post(self, event: tuple) -> None:
        self.events.put(event)

    def _drain_events(self) -> None:
        if getattr(self, "_closing", False):
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "row":
                    self._rebuild_rows()
                elif kind == "row_status":
                    item, text = payload
                    item.status = text
                    self._rebuild_rows()
                    self.status_lbl.configure(text=f"{item.path.name} {text}")
                elif kind == "cur_progress":
                    self.cur_bar["value"] = payload
                elif kind == "all_progress":
                    pct, _ = payload
                    self.all_bar["value"] = pct
                    self.pct_lbl.configure(text=f"{pct:.0f}%")
                elif kind == "finished":
                    self._on_finished(str(payload))
                elif kind == "engine_ok":
                    self._refresh_engine_state()
                    self.engine_btn.configure(state="normal")
                    self._log("转换引擎已就绪，可以开始转换了")
                elif kind == "engine_fail":
                    self.engine_btn.configure(state="normal")
                    messagebox.showerror(
                        "安装失败",
                        "自动安装没成功。请检查网络后重试，或手动把 ffmpeg.exe 放到工具的「引擎」文件夹里。\n\n"
                        f"详情：{payload}")
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)

    def _on_finished(self, summary: str) -> None:
        self.running = False
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.status_lbl.configure(text=summary)
        self._log(summary)
        if not self.stop_flag:
            self.cur_bar["value"] = 100
            self.all_bar["value"] = 100
            self.pct_lbl.configure(text="100%")
        if self.open_after.get():
            self._open_output()

    # ---------------- 其他 ----------------
    def _log(self, text: str) -> None:
        if not self.log_visible and "失败" in text:
            self._toggle_log()
        self.log_lines.append(text)
        del self.log_lines[:-300]
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _open_output(self) -> None:
        folder = self.output_dir()
        if folder is None:
            done = [i for i in self.items if i.output]
            folder = done[-1].output.parent if done else None
            if folder is None and self.items:
                folder = self.items[-1].path.parent
        if not folder:
            messagebox.showinfo("提示", "还没有输出文件夹。")
            return
        try:
            os.startfile(str(folder))  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("无法打开", str(exc))

    def _on_close(self) -> None:
        if self.running and not messagebox.askyesno("正在转换", "转换还没完成，确定要退出吗？"):
            return
        self._closing = True
        self.stop_flag = True
        self._close_preview()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self._save_config()
        self.root.destroy()


class PreviewPanel:
    """主界面右侧的预览区：看剪切范围、看调色效果。"""

    MAX_W = 460
    MAX_H = 200
    MAX_DECODE_W = 960  # 全屏放大时解码帧的最大宽度，避免帧太大拖慢播放
    FPS = 12

    def __init__(self, app: "App", item: Item, host: ttk.Frame):
        self.app = app
        self.item = item
        self.host = host
        self.proc: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self.frames: queue.Queue = queue.Queue(maxsize=4)
        self.playing = False
        self.closed = False
        self.photo = None
        self.position = 0.0
        self._job = None

        info = item.info
        self.duration = info.duration or 0.0
        self.src_w, self.src_h = info.width or 640, info.height or 360
        scale = min(self.MAX_W / self.src_w, self.MAX_H / self.src_h, 1.0)
        self.out_w = max(2, int(self.src_w * scale) // 2 * 2)
        self.out_h = max(2, int(self.src_h * scale) // 2 * 2)
        self._resize_job = None
        self.eq = self._eq_filter()
        self.range_start, self.range_end = self._range()

        body = ttk.Frame(host, style="Card.TFrame")
        body.pack(fill="both", expand=True)

        # 底部控制区贴底摆放，下边线始终与左侧列表底边对齐
        # 一排按钮：左侧播放控制，右侧设为起点/终点/关闭；六列等宽，随预览区宽度自动收缩
        btns = ttk.Frame(body, style="Card.TFrame")
        btns.pack(side="bottom", fill="x")
        for i, weight in enumerate((5, 5, 5, 7, 7, 4)):
            btns.columnconfigure(i, weight=weight, uniform="btn")
        self.play_btn = ttk.Button(btns, text="▶ 播放", style="Prev.TButton",
                                   command=self.toggle_play)
        self.play_btn.grid(row=0, column=0, sticky="ew")
        ttk.Button(btns, text="◀ 上帧", style="Prev.TButton",
                   command=lambda: self.step(-1)).grid(row=0, column=1, sticky="ew", padx=(2, 0))
        ttk.Button(btns, text="下帧 ▶", style="Prev.TButton",
                   command=lambda: self.step(1)).grid(row=0, column=2, sticky="ew", padx=(2, 0))
        ttk.Button(btns, text="设为起点", style="Prev.TButton",
                   command=self._set_start).grid(row=0, column=3, sticky="ew", padx=(5, 0))
        ttk.Button(btns, text="设为终点", style="Prev.TButton",
                   command=self._set_end).grid(row=0, column=4, sticky="ew", padx=(2, 0))
        ttk.Button(btns, text="关闭", style="Prev.TButton",
                   command=self.close).grid(row=0, column=5, sticky="ew", padx=(2, 0))

        # 播放进度条：自绘整段视频时间轴，滑块比系统默认缩小约 50%；
        # 截取区间蓝色高亮，两端竖线标记起止点，下方标注起止时间
        self.timebar = tk.Canvas(body, height=34, bg="#ffffff", highlightthickness=0)
        self.timebar.pack(side="bottom", fill="x", pady=(3, 1))
        self.timebar.bind("<Configure>", lambda _e: self._draw_timebar())
        self.timebar.bind("<Button-1>", self._on_timebar_press)
        self.timebar.bind("<B1-Motion>", self._on_timebar_drag)
        self.timebar.bind("<ButtonRelease-1>", self._on_timebar_release)
        self._dragging = False
        self._refresh_timebar()

        head = ttk.Frame(body, style="Card.TFrame")
        head.pack(side="bottom", fill="x", pady=(2, 0))
        ttk.Label(head, text=f"预览：{item.path.name}", style="Card.TLabel").pack(side="left")
        self.time_lbl = ttk.Label(head, text="00:00 / 00:00", style="Hint.TLabel")
        self.time_lbl.pack(side="right")

        # 画布占满剩余空间，窗口放大缩小时画面跟着缩放
        self.canvas = tk.Canvas(body, width=self.out_w, height=self.out_h,
                                bg="#000000", highlightthickness=0)
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.image_id = self.canvas.create_image(self.out_w // 2, self.out_h // 2,
                                                 anchor="center")
        self.tip = self.canvas.create_text(self.out_w // 2, self.out_h // 2,
                                           text="正在准备预览…", fill="#9aa4b2",
                                           font=(FONT, 10))

        self.show_at(self.range_start)
        self.host.after(30, self._tick)

    # ---------------- 画布随窗口缩放 ----------------
    def _on_canvas_resize(self, event) -> None:
        """窗口大小变了：画面保持比例缩放，居中显示，四周留黑边。"""
        if self.closed:
            return
        cw, ch = max(2, event.width), max(2, event.height)
        self.canvas.coords(self.image_id, cw // 2, ch // 2)
        self.canvas.coords(self.tip, cw // 2, ch // 2)
        scale = min(cw / self.src_w, ch / self.src_h, self.MAX_DECODE_W / self.src_w)
        out_w = max(2, int(self.src_w * scale) // 2 * 2)
        out_h = max(2, int(self.src_h * scale) // 2 * 2)
        if (out_w, out_h) == (self.out_w, self.out_h):
            return
        self.out_w, self.out_h = out_w, out_h
        # 拖动窗口时会连续触发，等停稳再按新尺寸重新解码
        if self._resize_job is not None:
            try:
                self.canvas.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.canvas.after(180, self._after_resize)

    def _after_resize(self) -> None:
        self._resize_job = None
        if self.closed:
            return
        if self.playing:
            self._start_stream()
        else:
            self.show_at(self.position)

    # ---------------- 进度条（整段时间轴 + 截取标记） ----------------
    TRACK_PAD = 8   # 轨道左右留白
    KNOB_W = 8      # 滑块宽（系统默认约 16，缩小 50%）
    KNOB_H = 16

    def _time_to_x(self, t: float) -> float:
        w = self.timebar.winfo_width()
        span = max(1, w - 2 * self.TRACK_PAD)
        ratio = (t / self.duration) if self.duration else 0.0
        return self.TRACK_PAD + max(0.0, min(1.0, ratio)) * span

    def _x_to_time(self, x: float) -> float:
        w = self.timebar.winfo_width()
        span = max(1, w - 2 * self.TRACK_PAD)
        ratio = max(0.0, min(1.0, (x - self.TRACK_PAD) / span))
        return ratio * self.duration

    def _draw_timebar(self) -> None:
        """画整段视频时间轴：灰色全程轨道、蓝色截取区间、起止竖线 + 时间标注、进度滑块。"""
        if self.closed:
            return
        bar = self.timebar
        bar.delete("all")
        w = bar.winfo_width()
        if w < 20:
            return
        left, right = self.TRACK_PAD, w - self.TRACK_PAD
        bar.create_rectangle(left, 2, right, 9, fill="#e5e7eb", width=0)
        if self.app.trim_on.get():
            x1 = self._time_to_x(self.range_start)
            x2 = self._time_to_x(self.range_end)
            bar.create_rectangle(x1, 2, x2, 9, fill="#2563eb", width=0)
            for x in (x1, x2):  # 截取开始、结束两个标记
                bar.create_rectangle(x - 1, 0, x + 1, 12, fill="#111827", width=0)
            # 开始、结束点下方标注截取位置时间
            bar.create_text(min(max(x1, 22), w - 22), 15, text=clock(self.range_start),
                            anchor="n", fill="#111827", font=(FONT, 8))
            bar.create_text(min(max(x2, 22), w - 22), 15, text=clock(self.range_end),
                            anchor="n", fill="#111827", font=(FONT, 8))
        else:
            bar.create_text(w // 2, 15, text="预览整段（未标记截取点）",
                            anchor="n", fill="#9aa4b2", font=(FONT, 8))
        # 进度滑块（当前播放位置，截取时正常移动，不跳回起止点）
        x = self._time_to_x(self.position)
        bar.create_rectangle(x - self.KNOB_W / 2, 0, x + self.KNOB_W / 2, self.KNOB_H,
                             fill="#0ea5e9", outline="#0369a1")

    def _refresh_timebar(self) -> None:
        if self.closed:
            return
        self._draw_timebar()

    # ---------------- 参数变化后自动刷新 ----------------
    def schedule_refresh(self) -> None:
        """参数刚被改过：等一小会儿再刷新，避免拖滑杆时连续截图。"""
        if self.closed:
            return
        if self._job is not None:
            try:
                self.host.after_cancel(self._job)
            except Exception:
                pass
        self._job = self.host.after(260, self._apply_adjust)

    def _apply_adjust(self) -> None:
        self._job = None
        if self.closed:
            return
        eq = self._eq_filter()
        start, end = self._range()
        if eq == self.eq and (start, end) == (self.range_start, self.range_end):
            self._refresh_timebar()
            return
        self.reload()

    # ---------------- 参数读取 ----------------
    def _eq_filter(self) -> str:
        adj = self.app.peek_adjust()
        brightness = adj.get("brightness", 0.0)
        contrast = adj.get("contrast", 1.0)
        saturation = adj.get("saturation", 1.0)
        if abs(brightness) < 1e-6 and abs(contrast - 1) < 1e-6 and abs(saturation - 1) < 1e-6:
            return ""
        return (f"eq=brightness={brightness:.2f}:"
                f"contrast={contrast:.2f}:saturation={saturation:.2f}")

    def _range(self) -> tuple[float, float]:
        adj = self.app.peek_adjust()
        start = adj.get("trim_start", 0.0)
        end = adj.get("trim_end", 0.0)
        if not end or end <= start:
            end = self.duration
        start = max(0.0, min(start, max(0.0, end - 0.1)))
        return start, end

    def _filter_chain(self) -> str:
        scale = f"scale={self.out_w}:{self.out_h}:flags=bilinear"
        return f"{self.eq},{scale}" if self.eq else scale

    # ---------------- 画面 ----------------
    def _draw(self, data: bytes) -> bool:
        if Image is None or ImageTk is None:
            return False
        try:
            image = Image.frombytes("RGB", (self.out_w, self.out_h), data)
            self.photo = ImageTk.PhotoImage(image)
            self.canvas.itemconfigure(self.image_id, image=self.photo)
            self.canvas.itemconfigure(self.tip, state="hidden")
            return True
        except Exception:
            return False

    def _clamp_position(self, position: float) -> float:
        """播放位置限制在截取区间内（未截取时区间就是整段）。"""
        return max(self.range_start, min(position, self.range_end))

    def show_at(self, position: float) -> None:
        """停住并显示指定位置的画面（position 为整段视频里的绝对秒数）。"""
        self._stop()
        self.position = self._clamp_position(position)
        self._sync_timebar()
        cmd = [self.app.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-ss", f"{self.position:.3f}", "-i", str(self.item.path), "-frames:v", "1",
               "-vf", self._filter_chain(), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=30,
                               creationflags=NO_WINDOW)
            if not self._draw(r.stdout or b""):
                self.canvas.itemconfigure(self.tip, text="这个位置取不到画面", state="normal")
        except Exception:
            self.canvas.itemconfigure(self.tip, text="预览失败，转换功能不受影响", state="normal")

    def _start_stream(self) -> None:
        self._stop()
        self.position = self._clamp_position(self.position)
        remaining = max(0.2, self.range_end - self.position)
        cmd = [self.app.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-re", "-ss", f"{self.position:.3f}",
               "-i", str(self.item.path), "-t", f"{remaining:.3f}",
               "-vf", self._filter_chain(), "-r", str(self.FPS),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL,
                                     creationflags=NO_WINDOW)
        self.playing = True
        self.play_btn.configure(text="⏸ 暂停")
        self.reader = threading.Thread(target=self._read_frames, daemon=True)
        self.reader.start()

    def _read_frames(self) -> None:
        size = self.out_w * self.out_h * 3
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            while not self.closed:
                data = proc.stdout.read(size)
                if not data or len(data) < size:
                    break
                while True:
                    try:
                        self.frames.put_nowait(data)
                        break
                    except queue.Full:
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            pass
        except Exception:
            pass

    def _tick(self) -> None:
        if self.closed:
            return
        try:
            while True:
                data = self.frames.get_nowait()
                if self._draw(data):
                    self.position = min(self.position + 1 / self.FPS, self.range_end)
                    self._sync_timebar()
        except queue.Empty:
            pass
        if self.playing and self.proc and self.proc.poll() is not None:
            self._pause()
        self.host.after(33, self._tick)

    def _sync_timebar(self) -> None:
        self._draw_timebar()
        # 进度条和时钟都按整段视频显示，截取后依然看到全程时间
        self.time_lbl.configure(text=f"{clock(self.position)} / {clock(self.duration)}")

    # ---------------- 控制 ----------------
    def toggle_play(self) -> None:
        if self.playing:
            self._pause()
            return
        # 已播到终点、或位置在截取区间外时，主动点播放就从截取起点开始
        if self.position >= self.range_end - 0.05 or self.position < self.range_start:
            self.position = self.range_start
        self._start_stream()

    def _pause(self) -> None:
        self._stop()
        self.play_btn.configure(text="▶ 播放")

    def _stop(self) -> None:
        self.playing = False
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None
        try:
            while True:
                self.frames.get_nowait()
        except queue.Empty:
            pass

    def step(self, direction: int) -> None:
        self._pause()
        self.show_at(self.position + direction / self.FPS)

    def _seek_to_x(self, x: float) -> None:
        self.position = self._clamp_position(self._x_to_time(x))
        self._sync_timebar()

    def _on_timebar_press(self, event) -> None:
        self._dragging = True
        if self.playing:
            self._pause()
        self._seek_to_x(event.x)

    def _on_timebar_drag(self, event) -> None:
        if self._dragging:
            self._seek_to_x(event.x)

    def _on_timebar_release(self, event) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self.show_at(self._clamp_position(self._x_to_time(event.x)))

    def _set_start(self) -> None:
        at = self.position
        end = (parse_time_input(self.app.trim_end_var.get()) or 0.0)
        if end and end <= at:
            end = 0.0  # 起点超过原终点时，终点改为「到结尾」
        self.app.trim_on.set(True)
        self.app.trim_start_var.set(clock(at))
        self.app.trim_end_var.set(clock(end) if end else "")
        self.app._on_trim_toggle()
        # 播放位置不动：滑块继续停在当前帧，不跳回起点
        self.reload()

    def _set_end(self) -> None:
        at = self.position
        start = (parse_time_input(self.app.trim_start_var.get()) or 0.0)
        if at <= start:
            start = 0.0  # 终点早于起点时，起点回到 0
        self.app.trim_on.set(True)
        self.app.trim_start_var.set(clock(start))
        self.app.trim_end_var.set(clock(at))
        self.app._on_trim_toggle()
        # 播放位置不动：滑块继续停在当前帧，不跳回终点
        self.reload()

    def reload(self) -> None:
        """重新读取主界面的剪切范围和调色参数，刷新当前画面。"""
        if self.closed:
            return
        eq = self._eq_filter()
        start, end = self._range()
        self.eq = eq
        self.range_start, self.range_end = start, end
        self._refresh_timebar()
        # 位置保持不变，只在落到新区间外时收回来
        self.position = self._clamp_position(self.position)
        if self.playing:
            self._start_stream()
        else:
            self.show_at(self.position)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._stop()
        self.play_btn.configure(text="▶ 播放")
        if self._job is not None:
            try:
                self.host.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        if self._resize_job is not None:
            try:
                self.canvas.after_cancel(self._resize_job)
            except Exception:
                pass
            self._resize_job = None
        for child in self.host.winfo_children():
            child.destroy()
        self.host.grid_remove()
        if getattr(self.app, "preview_panel", None) is self:
            self.app.preview_panel = None
        try:
            self.app.card_body.columnconfigure(0, weight=1, uniform="")
            self.app.card_body.columnconfigure(1, weight=0, uniform="")
            for col, width in (("name", 430), ("dur", 90), ("res", 130),
                               ("size", 100), ("status", 140)):
                self.app.tree.column(col, width=width)
            self.app.status_lbl.configure(text="就绪")
        except Exception:
            pass


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
