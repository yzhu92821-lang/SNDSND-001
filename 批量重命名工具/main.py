"""文件重命名工具启动入口。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rename_tool.ui import run  # noqa: E402


if __name__ == "__main__":
    sys.exit(run())
