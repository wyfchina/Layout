"""工作区案例目录的**共享写入门禁锁**（阶段 7A-2b）。

全部会改写 ``output/workspaces/<case_id>/`` 的路由（含 Excel / CDM_UNS 整包导入、画布保存、
元素增删、底图上传、情景克隆与删除、候选采纳、Hexaly / DXF / Simio 导入）必须接入同一把
:func:`workspace_case_write_lock`，临界区覆盖「进入写前检查 → 文件读写 / 暂存校验 →
原子落盘 / 目录替换结束」。

实现要点：

- 进程内按**规范绝对路径**加锁：``os.path.normcase(str(Path(dir).resolve()))``
  （Windows 下 ``normcase`` 归一大小写，避免同一目录因大小写差异拿到两把锁）；
- 可重入（``threading.RLock``）：路由层与引擎层（``write_case_package`` /
  ``update_workspace_case_anchors``）嵌套获取不会自锁；
- 支持非阻塞检查（``blocking=False``）：立即返回是否拿到锁，供并发自检与测试使用；
- 跨进程并发由 ``web/api/main.py`` 的 lifespan 单 worker 排他锁门禁兜底
  （同一 ``workspaces_dir`` 只允许一个工作进程）。
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

#: 规范路径 → 可重入锁（进程内唯一）
_LOCKS: dict[str, threading.RLock] = {}

#: 保护 _LOCKS 注册表本身
_REGISTRY_LOCK = threading.Lock()


def canonical_case_key(case_dir: Path | str) -> str:
    """锁键：规范绝对路径（Windows 归一大小写）。目录不存在时同样可解析。"""
    return os.path.normcase(str(Path(case_dir).resolve()))


def _lock_for(key: str) -> threading.RLock:
    with _REGISTRY_LOCK:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


@contextmanager
def workspace_case_write_lock(case_dir: Path | str, *, blocking: bool = True) -> Iterator[bool]:
    """按案例目录的共享写入门禁锁。

    ``blocking=True``（默认，路由与引擎写入一律使用）：等待直到拿到锁，``yield True``；
    ``blocking=False``：立即返回，拿到锁 ``yield True``、未拿到 ``yield False``（调用方必须自行中止）。
    """
    lock = _lock_for(canonical_case_key(case_dir))
    acquired = lock.acquire(blocking=blocking)
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


__all__ = ["canonical_case_key", "workspace_case_write_lock"]
