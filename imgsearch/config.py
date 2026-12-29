"""用户设置（JSON 文件）。"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import paths

DEFAULT_EXCLUDED_DIRS = [
    "node_modules", ".git", ".svn", ".hg", "__pycache__", ".venv", "venv", ".mypy_cache", ".ruff_cache",
    ".pytest_cache", "$RECYCLE.BIN", "System Volume Information", ".idea", ".vscode",
]


@dataclass
class Settings:
    threads: int = 0  # 0 = 自动（约 2/3 逻辑核心）
    strict_ratio: float = 0.85  # “只看高度相关”：保留分数 ≥ 最高分 × ratio 的结果
    strict_min: float = 0.2  # ……且不低于这个绝对分数
    excluded_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_DIRS))
    open_browser_on_start: bool = True

    @property
    def intra_op_threads(self) -> int:
        if self.threads > 0:
            return self.threads
        logical = max(1, __import__("os").cpu_count() or 1)
        return max(1, round(logical * 2 / 3))


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.data_dir() / "settings.json"
        self._lock = threading.Lock()
        self.data = Settings()
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            merged = asdict(Settings())
            merged.update({k: v for k, v in raw.items() if k in merged})
            self.data = Settings(**merged)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self.data), ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    def update(self, **changes) -> Settings:
        with self._lock:
            for k, v in changes.items():
                if not hasattr(self.data, k):
                    raise KeyError(k)
                setattr(self.data, k, v)
        self.save()
        return self.data
