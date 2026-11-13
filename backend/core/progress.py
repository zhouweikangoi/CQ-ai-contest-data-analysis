"""
上传/导入进度追踪器 — 支持 SSE 推送

多 worker 注意事项
------------------
状态快照会同步写一份到跨进程共享存储（``core.runtime_state``），因为
``POST /api/upload`` 与 ``GET /api/upload/progress`` 可能落在不同 worker 上；
若只放进程内存，SSE 会查不到 tracker，前端永远停在 waiting。

单 worker 行为不变：本地 tracker 仍是权威副本，共享库只是镜像。
"""
import asyncio
import time
from dataclasses import dataclass, field

from core import runtime_state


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
        # 所有状态变更都经过这里 → 在这里镜像到共享库，保证别的 worker 也能读到
        runtime_state.put_progress(self.upload_id, self.to_dict())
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

_HYDRATE_FIELDS = ("phase", "progress", "message", "current_table",
                   "tables_done", "total_tables", "rows_imported", "error")


def _hydrate(upload_id: str, payload: dict) -> ProgressTracker:
    """把共享库里的快照还原成本地 tracker（不带 waiters，供 SSE 读取）"""
    t = ProgressTracker(upload_id=upload_id)
    for k in _HYDRATE_FIELDS:
        if k in payload:
            setattr(t, k, payload[k])
    _trackers[upload_id] = t
    return t


def get_tracker(upload_id: str) -> ProgressTracker | None:
    """取 tracker：本地优先；本地没有则从共享库恢复（跨 worker 场景）。

    恢复出来的 tracker 只用于读取；真正推进度的是发起上传的那个 worker。
    """
    t = _trackers.get(upload_id)
    if t is not None:
        return t
    payload = runtime_state.get_progress(upload_id)
    if payload:
        return _hydrate(upload_id, payload)
    return None


def create_tracker(upload_id: str) -> ProgressTracker:
    """新建 tracker（只建本地，不写快照）

    不写快照是有意的：SSE 端发现没有 tracker 时也会调用本函数，若在这里落库，
    两个 worker 抢着建就会用「waiting」覆盖掉真实进度。
    """
    t = ProgressTracker(upload_id=upload_id)
    _trackers[upload_id] = t
    _cleanup()
    return t


def snapshot(upload_id: str) -> dict | None:
    """当前进度快照（本地优先，其次共享库）——SSE 用，跨 worker 可见"""
    t = _trackers.get(upload_id)
    if t is not None:
        return t.to_dict()
    return runtime_state.get_progress(upload_id)


def remove_tracker(upload_id: str) -> None:
    _trackers.pop(upload_id, None)
    runtime_state.delete_progress(upload_id)


def _cleanup() -> None:
    """清理超过 5 分钟的旧追踪器（本地 + 共享库）"""
    now = time.time()
    old = [uid for uid, t in _trackers.items() if now - t.created_at > 300]
    for uid in old:
        del _trackers[uid]
    runtime_state.cleanup_progress(300.0)
