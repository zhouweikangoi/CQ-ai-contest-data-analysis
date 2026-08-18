"""
上传/导入进度追踪器 — 支持 SSE 推送
"""
import asyncio
import time
from dataclasses import dataclass, field


@dataclass
class ProgressTracker:
    upload_id: str
    phase: str = "waiting"        # waiting | uploading | saving | importing | done | error
    progress: float = 0.0         # 0-100
    message: str = ""
    current_table: str = ""
    tables_done: int = 0
    total_tables: int = 0
    rows_imported: int = 0
    error: str | None = None
    result: dict | None = None
    created_at: float = field(default_factory=time.time)
    _waiters: list[asyncio.Event] = field(default_factory=list)

    # ── 前端轮询 / SSE 读取 ──

    def to_dict(self) -> dict:
        return {
            "phase": self.phase,
            "progress": round(self.progress, 1),
            "message": self.message,
            "current_table": self.current_table,
            "tables_done": self.tables_done,
            "total_tables": self.total_tables,
            "rows_imported": self.rows_imported,
            "error": self.error,
        }

    def subscribe(self) -> asyncio.Event:
        evt = asyncio.Event()
        self._waiters.append(evt)
        return evt

    def unsubscribe(self, evt: asyncio.Event) -> None:
        if evt in self._waiters:
            self._waiters.remove(evt)

    def _notify(self) -> None:
        for evt in self._waiters:
            evt.set()
        self._waiters.clear()

    # ── 后端写入 ──

    def set_uploading(self) -> None:
        self.phase = "uploading"
        self.progress = 0.0
        self.message = "正在上传文件..."
        self._notify()

    def set_saving(self) -> None:
        self.phase = "saving"
        self.progress = 40.0
        self.message = "文件上传完成，正在解析..."
        self._notify()

    def set_importing(self, total_tables: int) -> None:
        self.phase = "importing"
        self.total_tables = total_tables
        self.progress = 50.0
        self.message = f"正在导入 {total_tables} 张表..."
        self._notify()

    def update_table_progress(
        self, table_name: str, rows: int, tables_done: int
    ) -> None:
        self.current_table = table_name
        self.rows_imported += rows
        self.tables_done = tables_done
        # 导入阶段占 50%-95%
        if self.total_tables > 0:
            self.progress = 50.0 + 45.0 * (tables_done / self.total_tables)
        self.message = f"正在导入: {table_name} ({rows:,} 行)"
        self._notify()

    def set_done(self, result: dict) -> None:
        self.phase = "done"
        self.progress = 100.0
        self.result = result
        self.message = "导入完成!"
        self._notify()

    def set_error(self, error: str) -> None:
        self.phase = "error"
        self.error = error
        self.message = error
        self._notify()


# ── 全局存储 ──

_trackers: dict[str, ProgressTracker] = {}


def get_tracker(upload_id: str) -> ProgressTracker | None:
    return _trackers.get(upload_id)


def create_tracker(upload_id: str) -> ProgressTracker:
    t = ProgressTracker(upload_id=upload_id)
    _trackers[upload_id] = t
    _cleanup()
    return t


def remove_tracker(upload_id: str) -> None:
    _trackers.pop(upload_id, None)


def _cleanup() -> None:
    """清理超过 5 分钟的旧追踪器"""
    now = time.time()
    old = [uid for uid, t in _trackers.items() if now - t.created_at > 300]
    for uid in old:
        del _trackers[uid]
