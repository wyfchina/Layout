"""工作区案例目录的**无歧义完整目录清单摘要**与 ``previewToken`` 计算（阶段 7A-2b）。

用途：``update_anchors`` 全案配置替换事务在覆盖整座厂房工作区之前，必须核对整个案例目录
自预检以来未被任何画布保存、加删元素、底图上传或仿真导入修改过。本模块给出：

- :func:`build_workspace_manifest`：递归遍历目标工作区案例目录内部**全部条目**，产出规范清单；
- :func:`compute_workspace_case_version`：清单经稳定 JSON 序列化后的总 SHA-256（``targetCaseVersion``）；
- :func:`compute_preview_token`：``targetCaseId + targetCaseVersion + 上传 .xlsx 原始字节 SHA-256 +
  ignoreSampleRows + authorityStatusDefault`` 的稳定 JSON 序列化总 SHA-256。

安全与错误即中止门禁（**严禁跳过后继续提交**）：遇到任何符号链接、经 ``resolve()`` 越出
``case_dir.resolve()`` 边界的路径、既非普通文件也非目录的条目（FIFO/设备文件等）、或任意
文件读盘 ``OSError`` / 权限异常，一律立即抛 :class:`WorkspaceIntegrityError`
（``WORKSPACE_INTEGRITY_ERROR``），绝不忽略或降级。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

#: 规范清单 Schema 标识（写入清单对象本身，参与总摘要）
MANIFEST_SCHEMA = "layout-workspace-manifest-v1"

#: 受控错误码（路由层映射为 HTTP 错误信封）
WORKSPACE_INTEGRITY_ERROR = "WORKSPACE_INTEGRITY_ERROR"

#: 单次读盘块大小（1 MiB）
_CHUNK_BYTES = 1024 * 1024


class WorkspaceIntegrityError(Exception):
    """目录清单门禁失败：立即中止，禁止忽略或降级后继续提交。"""

    error_code = WORKSPACE_INTEGRITY_ERROR

    def __init__(self, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.path = path


def _sha256_file(path: Path) -> tuple[int, str]:
    """返回 ``(字节长度, sha256 十六进制)``；任何读盘异常转受控错误。"""
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise WorkspaceIntegrityError(
            f"读取文件失败，已中止目录清单计算：{path.as_posix()}（{type(exc).__name__}: {exc}）",
            path=path.as_posix(),
        ) from exc
    return size, digest.hexdigest()


def build_workspace_manifest(case_dir: Path) -> dict[str, Any]:
    """递归遍历 ``case_dir`` 内部全部条目，返回规范清单对象。

    返回结构::

        {"schema": "layout-workspace-manifest-v1",
         "dirs":  ["相对路径（正斜杠）", ...],           # 严格字典序升序，含空子目录
         "files": [{"path": ..., "size": ..., "sha256": ...}, ...]}  # 按 path 严格字典序升序
    """
    root = Path(case_dir)
    if root.is_symlink():
        raise WorkspaceIntegrityError(
            f"工作区案例目录本身是符号链接，拒绝计算目录清单：{root.as_posix()}",
            path=root.as_posix(),
        )
    if not root.exists() or not root.is_dir():
        raise WorkspaceIntegrityError(
            f"工作区案例目录不存在或不是目录：{root.as_posix()}",
            path=root.as_posix(),
        )

    try:
        root_resolved = root.resolve()
    except OSError as exc:
        raise WorkspaceIntegrityError(
            f"解析案例目录失败：{root.as_posix()}（{type(exc).__name__}: {exc}）",
            path=root.as_posix(),
        ) from exc

    dirs: list[str] = []
    files: list[dict[str, Any]] = []
    pending: list[Path] = [root]

    while pending:
        current = pending.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            raise WorkspaceIntegrityError(
                f"读取目录失败，已中止目录清单计算：{current.as_posix()}（{type(exc).__name__}: {exc}）",
                path=current.as_posix(),
            ) from exc

        for entry in entries:
            path = Path(entry.path)
            rel = path.relative_to(root).as_posix()

            if entry.is_symlink():
                raise WorkspaceIntegrityError(
                    f"发现符号链接，拒绝继续计算目录清单：{rel}",
                    path=rel,
                )

            try:
                resolved = path.resolve()
            except OSError as exc:
                raise WorkspaceIntegrityError(
                    f"解析路径失败，已中止目录清单计算：{rel}（{type(exc).__name__}: {exc}）",
                    path=rel,
                ) from exc
            if resolved != root_resolved and root_resolved not in resolved.parents:
                raise WorkspaceIntegrityError(
                    f"路径越出案例目录边界，拒绝继续计算目录清单：{rel}",
                    path=rel,
                )

            if entry.is_dir(follow_symlinks=False):
                dirs.append(rel)
                pending.append(path)
                continue
            if entry.is_file(follow_symlinks=False):
                size, digest = _sha256_file(path)
                files.append({"path": rel, "size": size, "sha256": digest})
                continue
            raise WorkspaceIntegrityError(
                f"存在既非普通文件也非目录的条目，拒绝继续计算目录清单：{rel}",
                path=rel,
            )

    dirs.sort()
    files.sort(key=lambda item: item["path"])
    return {"schema": MANIFEST_SCHEMA, "dirs": dirs, "files": files}


def _stable_json(payload: Any) -> str:
    """稳定 JSON 序列化：键排序、紧凑分隔符、非 ASCII 原样（UTF-8）。"""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_workspace_case_version(case_dir: Path) -> str:
    """完整目录清单摘要：``targetCaseVersion``（十六进制 SHA-256）。"""
    manifest = build_workspace_manifest(case_dir)
    return hashlib.sha256(_stable_json(manifest).encode("utf-8")).hexdigest()


def compute_preview_token(
    *,
    target_case_id: str,
    target_case_version: str,
    upload_sha256: str,
    ignore_sample_rows: bool,
    authority_status_default: str,
) -> str:
    """预检令牌：绑定目标案例、目录清单摘要、上传字节与两个导入开关。"""
    payload = {
        "authorityStatusDefault": str(authority_status_default),
        "ignoreSampleRows": bool(ignore_sample_rows),
        "targetCaseId": str(target_case_id),
        "targetCaseVersion": str(target_case_version),
        "uploadSha256": str(upload_sha256),
    }
    return hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()


__all__ = [
    "MANIFEST_SCHEMA",
    "WORKSPACE_INTEGRITY_ERROR",
    "WorkspaceIntegrityError",
    "build_workspace_manifest",
    "compute_preview_token",
    "compute_workspace_case_version",
]
