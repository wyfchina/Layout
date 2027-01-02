"""阶段 4A-1：标准化 6 页签中文 Excel 导入模板生成器（依赖已预装的 ``openpyxl``）。

模板面向工艺 / IE 人员：第 1 行中文业务表头（加粗浅灰底 + 冻结首行）、第 2 行填写说明与默认值
提示（导入解析器自动跳过）、关键枚举列附 Excel 下拉数据有效性；``with_samples=True`` 时附带一组
精简但闭环的示例数据（3 工位 / 1 物料 / 2 设备 / 2 流线 / 1 净距规则），下载后直接回导即可建案并
通过阶段 1 评估。

示例行号登记在隐藏页签 :data:`META_SHEET` 中，导入侧据此实现「忽略示例行」开关，
不在业务页签里塞入额外标记列。
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from engine.solvers.metric_policy import PERIOD_CONVERSION_KEY_LABELS, PERIOD_CONVERSION_KEYS

SHEET_PROJECT = "1_项目信息"
SHEET_ROLES = "2_工位与区域"
SHEET_MATERIALS = "3_物料与产量"
SHEET_EQUIPMENT = "4_搬运设备"
SHEET_FLOWS = "5_物料流线"
SHEET_RULES = "6_空间约束规则"

#: 隐藏元数据页签：登记各页签示例行号，供「忽略示例行」开关使用
META_SHEET = "_模板元数据"
INSTRUCTION_MARKER = "【填写说明】"
HEADER_FILL = PatternFill(fill_type="solid", fgColor="D9D9D9")
INSTRUCTION_FILL = PatternFill(fill_type="solid", fgColor="FFF2CC")
DROPDOWN_FIRST_ROW = 3
DROPDOWN_LAST_ROW = 200

# ---------------------------------------------------------------------------
# 中文下拉标签 → 冻结契约枚举（导入侧接受中文标签与英文枚举值两种写法）
# ---------------------------------------------------------------------------

SPACE_CLASS_LABELS: dict[str, str] = {
    "工位": "workstation",
    "仓储区": "storage",
    "月台/装卸口": "dock",
    "缓存区": "buffer",
    "检验区": "inspection",
    "辅助用房": "utility",
}
MATERIAL_CLASS_LABELS: dict[str, str] = {
    "成品": "finished_good",
    "在制品": "wip",
    "原材料": "raw_material",
    "库存单位": "sku",
}
TRANSPORT_MODE_LABELS: dict[str, str] = {
    "人工手推车": "manual_cart",
    "手动液压车": "pallet_jack",
    "叉车": "forklift",
    "AGV": "agv",
    "输送线": "conveyor",
    "行车/起重机": "crane",
    "步行": "pedestrian",
}
FLOW_TYPE_LABELS: dict[str, str] = {
    "工艺路线": "process_routing",
    "起止车次": "from_to_trip",
    "主观关系": "subjective_opinion",
}
RULE_CATEGORY_LABELS: dict[str, str] = {
    "安全隔离": "safety_separation",
    "防污染": "contamination",
    "噪热振": "noise_heat_vibration",
    "消防": "fire_code",
    "工艺邻近": "process_proximity",
}
DISTANCE_BASIS_LABELS: dict[str, str] = {
    "边缘净距": "edge_to_edge",
    "中心距": "center_to_center",
}
SEVERITY_LABELS: dict[str, str] = {
    "硬门控": "hard_gate",
    "预警": "warning",
}
YES_NO_LABELS: dict[str, bool] = {
    "是": True,
    "否": False,
}
PERIOD_LABELS: dict[str, str] = {
    "每班": "per_shift",
    "每日": "per_day",
    "每周": "per_week",
    "每月": "per_month",
    "每年": "per_year",
}
DATA_ORIGIN_LABELS: dict[str, str] = {
    "生产实绩": "production",
    "演示样例": "synthetic_demo",
    "仿真推演": "simulation",
}
#: 阶段 7A-2a：案例级口径三列的中文下拉（取值与 ``metric_policy`` 冻结枚举 1:1）
PR_FT_OVERLAP_LABELS: dict[str, str] = {
    "未确认": "unknown",
    "已确认互不重叠": "disjoint_confirmed",
    "存在重叠": "overlapping",
}
PHYSICAL_SCOPE_LABELS: dict[str, str] = {
    "自动": "auto",
    "仅工艺路线": "pr_only",
    "仅起止车次": "ft_only",
    "工艺与起止合并": "physical_pr_ft",
}
RANKING_METRIC_LABELS: dict[str, str] = {
    "自动": "auto",
    "工艺路线总距": "tvdActualPr",
    "起止车次总距": "tvdActualFt",
    "合并物理总距": "tvdActualPhysical",
    "主观关系评分": "tvdActualSu",
}
CLOSENESS_GRADES: tuple[str, ...] = ("A", "E", "I", "O", "U", "X")

#: 关键列的中文别名（导入侧容忍用户在表头里写等价说法）
HEADER_ALIASES: dict[str, str] = {
    "厂房宽度(m)": "厂房宽(m)",
    "厂房长度(m)": "厂房长(m)",
    "年周期数(天)": "年周期数",
    "旋转角(度)": "旋转角(°)",
    "额定速度": "额定速度(m/s)",
    "装卸时间": "装卸时间(s)",
    "净宽要求": "净宽要求(m)",
    "净高要求": "净高要求(m)",
    "转弯半径": "转弯半径(m)",
    "购置成本": "购置成本(元)",
    "能耗": "能耗(元/h)",
    "人工": "人工(元/h)",
    "单件重": "单件重(kg)",
    "最小距离": "最小距离(m)",
    "最大距离": "最大距离(m)",
    "高度": "高度(m)",
    "宽": "宽(m)",
    "长": "长(m)",
    "中心X": "中心X(m)",
    "中心Y": "中心Y(m)",
}


@dataclass(frozen=True)
class SheetSpec:
    """单个页签的表头、填写说明、下拉列与示例数据。"""

    name: str
    headers: tuple[str, ...]
    instructions: tuple[str, ...]
    dropdowns: Mapping[str, tuple[str, ...]]
    samples: tuple[tuple[Any, ...], ...]
    #: 阶段 7A-2a：可选表头（旧 4A 模板缺这些列不报错，导入侧按安全默认值解析）
    optional_headers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if len(self.headers) != len(self.instructions):
            raise ValueError(f"{self.name} 表头与说明列数不一致")
        unknown = [header for header in self.optional_headers if header not in self.headers]
        if unknown:
            raise ValueError(f"{self.name} 可选表头不在表头中：{'、'.join(unknown)}")

    @property
    def required_headers(self) -> tuple[str, ...]:
        """导入侧必需表头（可选列缺失时旧模板继续可用）。"""
        return tuple(header for header in self.headers if header not in self.optional_headers)


#: 阶段 7A-2a：跨周期换算参数列（键与中文列名与 ``metric_policy`` 严格 1:1）
PERIOD_CONVERSION_COLUMNS: tuple[tuple[str, str], ...] = tuple(
    (key, PERIOD_CONVERSION_KEY_LABELS[key]) for key in PERIOD_CONVERSION_KEYS
)
#: 1_项目信息 新增 8 个可选列（3 个口径枚举 + 5 个规范换算参数）
PROJECT_OPTIONAL_HEADERS: tuple[str, ...] = (
    "PR/FT重叠状态",
    "默认物理来源",
    "默认排名指标",
    *(label for _key, label in PERIOD_CONVERSION_COLUMNS),
)
#: 6_空间约束规则 新增 1 个可选列
RULE_OPTIONAL_HEADERS: tuple[str, ...] = ("是否启用",)

#: 换算参数列的用途提示（按 ``PERIOD_CONVERSION_COLUMNS`` 顺序生成，列名不另行硬编码）
_PERIOD_CONVERSION_HINTS: dict[str, str] = {
    "shiftsPerDay": "每班↔每日",
    "daysPerWeek": "每日↔每周",
    "weeksPerMonth": "每周↔每月",
    "monthsPerYear": "每月↔每年",
    "daysPerYear": "每日↔每年",
}
PROJECT_OPTIONAL_INSTRUCTIONS: tuple[str, ...] = (
    "选填，默认「未确认」；确认工艺路线与起止车次互不重叠后才可选「已确认互不重叠」",
    "选填，默认「自动」；选「工艺与起止合并」前必须先确认互不重叠",
    "选填，默认「自动」；选「合并物理总距」前必须先确认互不重叠",
    *(
        f"选填，用于{_PERIOD_CONVERSION_HINTS.get(key, '跨周期')}换算，必须为有限正数；留空按缺参处理"
        for key, _label in PERIOD_CONVERSION_COLUMNS
    ),
)
RULE_OPTIONAL_INSTRUCTIONS: tuple[str, ...] = (
    "选填，默认「是」；选「否」时规则与引用原样保留在台账，但不参与违约判定",
)

PROJECT_HEADERS: tuple[str, ...] = (
    "案例名称",
    "案例编号",
    "厂房宽(m)",
    "厂房长(m)",
    "评价周期",
    "周期工时(h)",
    "年周期数",
    "目标利用率",
    "数据来源",
    *PROJECT_OPTIONAL_HEADERS,
)
ROLE_HEADERS: tuple[str, ...] = (
    "工位名称",
    "工位编码",
    "空间类型",
    "宽(m)",
    "长(m)",
    "中心X(m)",
    "中心Y(m)",
    "旋转角(°)",
    "是否锁定",
    "能力标签",
    "高度(m)",
    "企业",
    "工厂",
    "车间",
    "工段",
)
MATERIAL_HEADERS: tuple[str, ...] = (
    "物料名称",
    "物料编码",
    "物料类别",
    "计划产量",
    "产量周期",
    "单件重(kg)",
    "主观权重",
)
EQUIPMENT_HEADERS: tuple[str, ...] = (
    "设备名称",
    "设备编码",
    "搬运方式",
    "额定速度(m/s)",
    "装卸时间(s)",
    "默认载量",
    "可用台数",
    "综合效率",
    "净宽要求(m)",
    "净高要求(m)",
    "转弯半径(m)",
    "购置成本(元)",
    "能耗(元/h)",
    "人工(元/h)",
)
FLOW_HEADERS: tuple[str, ...] = (
    "流线名称",
    "流线编码",
    "流线类型",
    "起点工位",
    "终点工位",
    "物料",
    "搬运设备",
    "流量系数",
    "周期车次",
    "单元载量",
    "密切度等级",
    "评估人",
)
RULE_HEADERS: tuple[str, ...] = (
    "规则名称",
    "规则编码",
    "规则类别",
    "工位A",
    "工位B",
    "最小距离(m)",
    "严重级别",
    "测距基准",
    "最大距离(m)",
    "触发说明",
    "系统动作",
    "现场处理",
    *RULE_OPTIONAL_HEADERS,
)

SHEET_SPECS: tuple[SheetSpec, ...] = (
    SheetSpec(
        name=SHEET_PROJECT,
        headers=PROJECT_HEADERS,
        instructions=(
            "必填，案例中文名称",
            "选填，留空则按案例名称自动生成；仅限字母数字下划线连字符",
            "必填，厂房内墙宽度（X 方向），默认 40",
            "必填，厂房内墙长度（Y 方向），默认 24",
            "选填，默认「每日」",
            "选填，默认 8.0",
            "选填，默认 250",
            "选填，默认 0.85（0–1 之间）",
            "选填，默认「生产实绩」",
            *PROJECT_OPTIONAL_INSTRUCTIONS,
        ),
        dropdowns={
            "评价周期": tuple(PERIOD_LABELS),
            "数据来源": tuple(DATA_ORIGIN_LABELS),
            "PR/FT重叠状态": tuple(PR_FT_OVERLAP_LABELS),
            "默认物理来源": tuple(PHYSICAL_SCOPE_LABELS),
            "默认排名指标": tuple(RANKING_METRIC_LABELS),
        },
        samples=(
            ("示例车间（模板演示）", "demo-shop-01", 40.0, 24.0, "每日", 8.0, 250, 0.85, "演示样例")
            + (None,) * len(PROJECT_OPTIONAL_HEADERS),
        ),
        optional_headers=PROJECT_OPTIONAL_HEADERS,
    ),
    SheetSpec(
        name=SHEET_ROLES,
        headers=ROLE_HEADERS,
        instructions=(
            "必填，工位/区域中文名称",
            "选填，留空按名称自动生成小写短横线编码",
            "必填，从下拉选择",
            "选填，默认 4.0",
            "选填，默认 4.0",
            "选填；与中心Y同时留空则自动排入暂存带",
            "选填；与中心X同时留空则自动排入暂存带",
            "选填，默认 0",
            "选填，默认「否」",
            "选填，多个标签用英文逗号分隔",
            "选填，默认 2.5",
            "选填，默认 unspecified",
            "选填，默认 unspecified",
            "选填，默认 unspecified",
            "选填，默认 unspecified",
        ),
        dropdowns={
            "空间类型": tuple(SPACE_CLASS_LABELS),
            "是否锁定": tuple(YES_NO_LABELS),
        },
        samples=(
            (
                "收货月台",
                "dock-in",
                "月台/装卸口",
                4.0,
                4.0,
                6.0,
                6.0,
                0.0,
                "否",
                "receiving,forklift-dock",
                3.0,
                "demo-mfg",
                "plant-01",
                "warehouse",
                "receiving",
            ),
            (
                "粗加工区",
                "cnc-rough",
                "工位",
                6.0,
                5.0,
                16.0,
                8.0,
                0.0,
                "否",
                "cnc-milling,roughing",
                2.5,
                "demo-mfg",
                "plant-01",
                "machining",
                "rough",
            ),
            (
                "成品检验区",
                "qa-final",
                "检验区",
                4.0,
                4.0,
                None,
                None,
                0.0,
                "否",
                "inspection,cmm",
                2.5,
                "demo-mfg",
                "plant-01",
                "quality",
                "final-qa",
            ),
        ),
    ),
    SheetSpec(
        name=SHEET_MATERIALS,
        headers=MATERIAL_HEADERS,
        instructions=(
            "必填",
            "选填，留空按名称自动生成",
            "必填，从下拉选择",
            "必填，每周期计划产量（非负）",
            "选填，默认与项目评价周期一致",
            "选填，单件重量 kg",
            "选填，默认 1.0",
        ),
        dropdowns={
            "物料类别": tuple(MATERIAL_CLASS_LABELS),
            "产量周期": tuple(PERIOD_LABELS),
        },
        samples=(("A 型铝合金壳体", "HOUSING-A", "成品", 400.0, "每日", 4.5, 1.0),),
    ),
    SheetSpec(
        name=SHEET_EQUIPMENT,
        headers=EQUIPMENT_HEADERS,
        instructions=(
            "必填",
            "选填，留空按名称自动生成",
            "必填，从下拉选择",
            "必填，额定行驶速度 m/s（>0）",
            "必填，单次装卸时间 s（≥0）",
            "必填，默认单元载量（>0）",
            "必填，可用台数（≥0 整数）",
            "选填，默认 0.85",
            "选填，留空按搬运方式取参考值（叉车 2.5）",
            "选填，留空按搬运方式取参考值（叉车 2.2）",
            "选填，留空按搬运方式取参考值",
            "选填，默认 0",
            "选填，默认 0",
            "选填，默认 0",
        ),
        dropdowns={"搬运方式": tuple(TRANSPORT_MODE_LABELS)},
        samples=(
            (
                "2t 电动平衡重叉车",
                "forklift-2t",
                "叉车",
                2.0,
                60.0,
                20.0,
                2,
                0.85,
                2.5,
                2.2,
                2.2,
                180000.0,
                20.0,
                80.0,
            ),
            (
                "人工手推周转车",
                "manual-cart",
                "人工手推车",
                1.0,
                30.0,
                10.0,
                2,
                0.85,
                1.0,
                1.8,
                1.0,
                2000.0,
                0.0,
                60.0,
            ),
        ),
    ),
    SheetSpec(
        name=SHEET_FLOWS,
        headers=FLOW_HEADERS,
        instructions=(
            "必填",
            "选填，留空按名称自动生成",
            "必填，从下拉选择",
            "必填，填工位名称或编码",
            "必填，填工位名称或编码",
            "工艺路线/主观关系必填，填物料名称或编码",
            "工艺路线/起止车次必填，填设备名称或编码",
            "工艺路线必填（>0）",
            "起止车次必填（≥0）",
            "选填，留空取设备默认载量",
            "主观关系必填（A/E/I/O/U/X）",
            "主观关系选填，留空自动新建默认评估人",
        ),
        dropdowns={
            "流线类型": tuple(FLOW_TYPE_LABELS),
            "密切度等级": CLOSENESS_GRADES,
        },
        samples=(
            (
                "毛坯入库",
                "flow-01",
                "工艺路线",
                "收货月台",
                "粗加工区",
                "A 型铝合金壳体",
                "2t 电动平衡重叉车",
                1.0,
                None,
                20.0,
                None,
                None,
            ),
            (
                "完工送检",
                "flow-02",
                "起止车次",
                "粗加工区",
                "成品检验区",
                None,
                "人工手推周转车",
                None,
                24.0,
                None,
                None,
                None,
            ),
        ),
    ),
    SheetSpec(
        name=SHEET_RULES,
        headers=RULE_HEADERS,
        instructions=(
            "必填",
            "选填，留空按名称自动生成",
            "必填，从下拉选择",
            "必填，填工位名称或编码",
            "必填，填工位名称或编码",
            "必填，最小间距 m（≥0）",
            "必填，从下拉选择",
            "选填，默认「边缘净距」",
            "选填",
            "选填，留空按规则类别自动补齐",
            "选填，留空按规则类别自动补齐",
            "选填，留空按规则类别自动补齐",
            *RULE_OPTIONAL_INSTRUCTIONS,
        ),
        dropdowns={
            "规则类别": tuple(RULE_CATEGORY_LABELS),
            "严重级别": tuple(SEVERITY_LABELS),
            "测距基准": tuple(DISTANCE_BASIS_LABELS),
            "是否启用": tuple(YES_NO_LABELS),
        },
        samples=(
            (
                "粗加工与检验净距",
                "rule-rough-qa",
                "噪热振",
                "粗加工区",
                "成品检验区",
                2.0,
                "硬门控",
                "边缘净距",
                None,
                None,
                None,
                None,
            )
            + (None,) * len(RULE_OPTIONAL_HEADERS),
        ),
        optional_headers=RULE_OPTIONAL_HEADERS,
    ),
)


def spec_by_name(name: str) -> SheetSpec:
    for spec in SHEET_SPECS:
        if spec.name == name:
            return spec
    raise KeyError(f"未登记的模板页签：{name}")


def _style_header(worksheet: Any, headers: Sequence[str]) -> None:
    for index, header in enumerate(headers, start=1):
        cell = worksheet.cell(row=1, column=index, value=header)
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
    worksheet.freeze_panes = "A2"


def _write_instruction_row(worksheet: Any, spec: SheetSpec) -> None:
    for index, text in enumerate(spec.instructions, start=1):
        cell = worksheet.cell(row=2, column=index)
        cell.value = f"{INSTRUCTION_MARKER}{text}" if index == 1 else text
        cell.fill = INSTRUCTION_FILL
        cell.alignment = Alignment(wrap_text=False, vertical="center")


def _add_dropdowns(worksheet: Any, spec: SheetSpec) -> None:
    for header, options in spec.dropdowns.items():
        if header not in spec.headers:
            raise ValueError(f"{spec.name} 下拉列 {header} 不在表头中")
        column = get_column_letter(spec.headers.index(header) + 1)
        validation = DataValidation(
            type="list",
            formula1='"' + ",".join(options) + '"',
            allow_blank=True,
            showErrorMessage=True,
            errorTitle="取值不在允许范围内",
            error=f"请从下拉列表中选择：{', '.join(options)}",
        )
        worksheet.add_data_validation(validation)
        validation.add(f"{column}{DROPDOWN_FIRST_ROW}:{column}{DROPDOWN_LAST_ROW}")


def build_template_workbook(*, with_samples: bool = True) -> Workbook:
    """生成 6 页签中文模板工作簿（含隐藏元数据页签登记示例行号）。"""
    workbook = Workbook()
    workbook.remove(workbook.active)

    sample_rows: dict[str, list[int]] = {}
    for spec in SHEET_SPECS:
        worksheet = workbook.create_sheet(title=spec.name)
        _style_header(worksheet, spec.headers)
        _write_instruction_row(worksheet, spec)
        _add_dropdowns(worksheet, spec)

        rows: list[int] = []
        if with_samples:
            for offset, sample in enumerate(spec.samples):
                row = DROPDOWN_FIRST_ROW + offset
                for index, value in enumerate(sample, start=1):
                    worksheet.cell(row=row, column=index, value=value)
                rows.append(row)
        sample_rows[spec.name] = rows

        for index, header in enumerate(spec.headers, start=1):
            worksheet.column_dimensions[get_column_letter(index)].width = max(12, len(header) * 2 + 4)

    meta = workbook.create_sheet(title=META_SHEET)
    meta.append(["页签", "示例行号"])
    for name, rows in sample_rows.items():
        meta.append([name, ",".join(str(row) for row in rows)])
    meta.sheet_state = "hidden"
    return workbook


def export_template_bytes(*, with_samples: bool = True) -> bytes:
    """把模板序列化为 ``.xlsx`` 字节流（供 ``GET /api/templates/excel`` 直接返回）。"""
    workbook = build_template_workbook(with_samples=with_samples)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def sample_rows_from_workbook(workbook: Any) -> dict[str, set[int]]:
    """从隐藏元数据页签读回各页签示例行号（页签缺失或格式异常时返回空映射）。"""
    if META_SHEET not in getattr(workbook, "sheetnames", []):
        return {}
    worksheet = workbook[META_SHEET]
    mapping: dict[str, set[int]] = {}
    for row in worksheet.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        raw = str(row[1] or "")
        numbers = {int(item) for item in raw.split(",") if item.strip().isdigit()}
        if numbers:
            mapping[str(row[0])] = numbers
    return mapping


def canonical_header(header: Any) -> str:
    """把用户可能改写过的表头归一化为模板标准列名。"""
    text = str(header or "").strip()
    return HEADER_ALIASES.get(text, text)
