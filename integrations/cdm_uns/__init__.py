"""Layout ↔ CDM_UNS 统一底座边界适配包（BL-006 Phase 2）。

仅依赖 `sc-cdm-core >= 0.3.0`、Python 标准库与 Layout 公开契约 API，
不修改 Layout 既有数据库结构、核心计算引擎或 `engine/adapters/cdm_uns_adapter.py`。
"""

from .bundle_importer import (
    LayoutCdmImportError,
    export_layout_simulation_bundle,
    fetch_and_import_anchor_bundle,
    import_anchor_bundle_to_layout_case,
)

__all__ = [
    "LayoutCdmImportError",
    "export_layout_simulation_bundle",
    "fetch_and_import_anchor_bundle",
    "import_anchor_bundle_to_layout_case",
]
