/**
 * 阶段 4C-2 前端纯函数单测：DXF 文件前置校验、图层角色规则建议、中文标签映射、
 * 业务视角脱敏、映射表表单校验、映射配置解析与 FormData 组装。
 */

import { describe, expect, it } from 'vitest';

import type { DxfIssue, DxfLayerStat, DxfMapping, DxfSavedMapping } from '../api/types';
import {
  applySavedMapping,
  buildDxfImportForm,
  businessIssueText,
  byTypeText,
  DXF_MAX_BYTES,
  emptyMappingForm,
  engineeringIssueText,
  findTechLeaks,
  insunitsToUnit,
  issueTitle,
  layerRoleLabel,
  metersText,
  nodeTypeLabel,
  obstacleTypeLabel,
  parseMappingDocument,
  savedMappingLabel,
  severityLabel,
  suggestLayerRole,
  suggestMappingForm,
  toMappingPayload,
  toMappingSubmitPayload,
  transportModeLabel,
  unitLabel,
  unitScaleBusinessText,
  validateDxfFile,
  validateMappingForm,
} from './stage4c';

function stat(layer: string, overrides: Partial<DxfLayerStat> = {}): DxfLayerStat {
  return {
    layer,
    entityCount: 4,
    byType: { LWPOLYLINE: 3, CIRCLE: 1 },
    closedCount: 2,
    circleCount: 1,
    arcCount: 0,
    blockNames: [],
    bbox: [0, 0, 40000, 30000],
    paperspaceEntityCount: 0,
    ...overrides,
  };
}

function issue(overrides: Partial<DxfIssue> = {}): DxfIssue {
  return {
    code: 'ARC_APPROXIMATED',
    severity: 'warning',
    layer: 'WALL',
    handle: '2F3',
    column: '',
    message: '图层「WALL」的圆弧已按 1 cm 弦高容差折线近似（实体 handle 2F3）。',
    ...overrides,
  };
}

describe('DXF 文件前置校验', () => {
  it('仅接受 .dxf 且不超过 20 MB', () => {
    expect(validateDxfFile(null)).toContain('请先选择');
    expect(validateDxfFile({ name: 'plan.dxf', size: 1024 })).toBeNull();
    expect(validateDxfFile({ name: 'PLAN.DXF', size: DXF_MAX_BYTES })).toBeNull();
    expect(validateDxfFile({ name: 'plan.dxf', size: DXF_MAX_BYTES + 1 })).toContain('20 MB');
  });

  it('.dwg 立即给出 AutoCAD / 浩辰 / 中望另存为 DXF 2010/2018 ASCII 的中文指引', () => {
    const message = validateDxfFile({ name: '车间.dwg', size: 2048 }) ?? '';
    expect(message).toContain('.dwg');
    expect(message).toContain('AutoCAD');
    expect(message).toContain('浩辰');
    expect(message).toContain('中望');
    expect(message).toContain('DXF 2010');
    expect(message).toContain('DXF 2018');
    expect(message).toContain('ASCII');
  });

  it('其他扩展名一律拒绝并给出同一指引', () => {
    const message = validateDxfFile({ name: 'plan.pdf', size: 1024 }) ?? '';
    expect(message).toContain('仅支持上传 .dxf');
    expect(message).toContain('ASCII');
  });
});

describe('中文标签映射（业务视角不直出英文枚举）', () => {
  it('角色 / 障碍类型 / 通行方式 / 节点类型 / 单位 / 严重度均给中文', () => {
    expect(layerRoleLabel('floor_boundary')).toBe('厂房边界');
    expect(layerRoleLabel('obstacle')).toBe('建筑障碍');
    expect(layerRoleLabel('aisle')).toBe('走廊通道');
    expect(layerRoleLabel('station_hint')).toBe('工位候选提示');
    expect(layerRoleLabel('label_hint')).toBe('名称标注提示');
    expect(layerRoleLabel('ignore')).toBe('忽略');
    expect(obstacleTypeLabel('cleanroom_wall')).toBe('洁净室隔墙');
    expect(transportModeLabel('pallet_jack')).toBe('手动液压车');
    expect(nodeTypeLabel('dock_access')).toBe('月台口');
    expect(unitLabel('mm')).toBe('毫米（mm）');
    expect(unitLabel('')).toBe('未选择');
    expect(severityLabel('error')).toBe('阻断落盘');
    expect(severityLabel('warning')).toBe('提示（可继续）');
  });

  it('问题码一律给中文标题，未登记码不直出英文枚举', () => {
    expect(issueTitle({ code: 'SCALE_CHECK_MISMATCH' })).toBe('比例尺核验偏差超过 1%');
    expect(issueTitle({ code: 'STATION_OVERLAPS_NEW_OBSTACLE' })).toBe('既有工位与新障碍重叠');
    expect(issueTitle({ code: 'SOMETHING_ELSE' })).toBe('导入提示');
    expect(issueTitle({ code: 'SOMETHING_ELSE' })).not.toContain('_');
  });

  it('类型分布与米制长度格式化', () => {
    expect(byTypeText({ LWPOLYLINE: 3, CIRCLE: 1 })).toBe('LWPOLYLINE ×3、CIRCLE ×1');
    expect(byTypeText({})).toBe('—');
    expect(metersText(12.345)).toBe('12.35 m');
    expect(metersText(null)).toBe('—');
  });
});

describe('业务视角脱敏（隐藏 handle / 英文错误码 / 自动生成技术标识）', () => {
  it('隐藏实体 handle 与英文错误码枚举，保留图层名与中文说明', () => {
    const text = businessIssueText(issue());
    expect(text).toContain('WALL');
    expect(text).toContain('折线近似');
    expect(text).not.toContain('2F3');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('ID_COLLISION 隐藏自动生成的 obstacleId / nodeId / edgeId', () => {
    const text = businessIssueText(
      issue({
        code: 'ID_COLLISION',
        severity: 'error',
        message: '自动生成的节点 ID「AISLE-3」与其他图层冲突，请调整图层命名。',
      }),
    );
    expect(text).not.toContain('AISLE-3');
    expect(text).toContain('自动生成标识已隐藏');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('业务视角正文即使混入英文错误码枚举也会被清掉', () => {
    const text = businessIssueText(
      issue({ message: '预检发现 SCALE_CHECK_MISMATCH，请复核单位（handle=2F3）。' }),
    );
    expect(text).not.toContain('SCALE_CHECK_MISMATCH');
    expect(text).not.toContain('2F3');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('工程视角保留原文（code / layer / handle / column / message）', () => {
    const raw = engineeringIssueText(issue({ column: 'layers[0].role' }));
    expect(raw).toContain('ARC_APPROXIMATED');
    expect(raw).toContain('layer=WALL');
    expect(raw).toContain('handle=2F3');
    expect(raw).toContain('column=layers[0].role');
  });

  it('泄漏探测能识别英文错误码枚举、handle 与自动生成标识', () => {
    expect(findTechLeaks('存在 SCALE_CHECK_MISMATCH')).toContain('SCALE_CHECK_MISMATCH');
    expect(findTechLeaks('实体 handle 2F3')).toContain('handle');
    expect(findTechLeaks('节点「AISLE-3」冲突')).toContain('「AISLE-3」');
    expect(findTechLeaks('图层「WALL」的圆弧已折线近似')).toEqual([]);
  });

  it('隐藏既有工位等内部标识与自动生成 slug', () => {
    const text = businessIssueText(
      issue({
        code: 'STATION_OUTSIDE_NEW_FLOOR',
        severity: 'warning',
        message: '既有工位「role-cnc-02」越出本次导入的厂房边界，请在画布人工微调。',
      }),
    );
    expect(text).not.toContain('role-cnc-02');
    expect(text).toContain('内部标识已隐藏');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('英文字段名与空图层名不直出业务视角', () => {
    const text = businessIssueText(
      issue({
        code: 'WALL_OFFSET_APPLIED',
        severity: 'warning',
        layer: '',
        message: '图层「」的单线墙已按 wallThicknessM=0.2 m 双侧偏置生成 1 段闭合墙体。',
      }),
    );
    expect(text).not.toContain('wallThicknessM');
    expect(text).toContain('墙厚');
    expect(text).not.toContain('「」');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('泄漏探测覆盖内部标识、自动 slug、英文字段名与空图层名', () => {
    expect(findTechLeaks('既有工位「role-wash-01」重叠')).toContain('role-wash-01');
    expect(findTechLeaks('自动生成 wall_line-1 冲突')).toContain('wall_line-1');
    expect(findTechLeaks('已按 wallThicknessM=0.2 外扩')).toContain('wallThicknessM');
    expect(findTechLeaks('图层「」缺名')).toContain('「」');
  });
});

describe('图层角色规则建议（仅建议，需人工确认）', () => {
  it('按关键字预填角色与属性', () => {
    expect(suggestLayerRole('WALL')).toMatchObject({
      role: 'obstacle',
      obstacleType: 'wall',
      blocksRouting: true,
    });
    expect(suggestLayerRole('墙体')).toMatchObject({ role: 'obstacle', obstacleType: 'wall' });
    expect(suggestLayerRole('COLUMN')).toMatchObject({ role: 'obstacle', obstacleType: 'column' });
    expect(suggestLayerRole('立柱')).toMatchObject({ role: 'obstacle', obstacleType: 'column' });
    expect(suggestLayerRole('AISLE')).toMatchObject({ role: 'aisle', widthM: 2 });
    expect(suggestLayerRole('通道')).toMatchObject({ role: 'aisle' });
    expect(suggestLayerRole('BOUNDARY')).toMatchObject({ role: 'floor_boundary' });
    expect(suggestLayerRole('厂房边界')).toMatchObject({ role: 'floor_boundary' });
    expect(suggestLayerRole('STATION')).toMatchObject({ role: 'station_hint' });
    expect(suggestLayerRole('标注')).toMatchObject({ role: 'label_hint' });
  });

  it('未命中关键字一律建议忽略，绝不猜测几何语义', () => {
    const suggestion = suggestLayerRole('MISC_2024');
    expect(suggestion.role).toBe('ignore');
    expect(suggestion.obstacleType).toBeUndefined();
    expect(suggestion.reason).toContain('忽略');
  });

  it('$INSUNITS 仅在可映射时预填单位，未指定绝不默认', () => {
    expect(insunitsToUnit(1)).toBe('inch');
    expect(insunitsToUnit(4)).toBe('mm');
    expect(insunitsToUnit(5)).toBe('cm');
    expect(insunitsToUnit(6)).toBe('m');
    expect(insunitsToUnit(0)).toBe('');
    expect(insunitsToUnit(null)).toBe('');
    expect(insunitsToUnit(7)).toBe('');
  });

  it('初始表单显式列出全部图层，未命中的按忽略处理', () => {
    const form = suggestMappingForm([stat('WALL'), stat('BOUNDARY'), stat('MISC')], 4);
    expect(form.unit).toBe('mm');
    expect(form.rows.map((row) => row.layer)).toEqual(['WALL', 'BOUNDARY', 'MISC']);
    expect(form.rows[0].role).toBe('obstacle');
    expect(form.rows[1].role).toBe('floor_boundary');
    expect(form.rows[2].role).toBe('ignore');
    expect(form.reusedSourceDxfSha256).toBeNull();
  });
});

describe('映射表前端校验（与后端同口径）', () => {
  function baseForm() {
    const form = suggestMappingForm([stat('BOUNDARY'), stat('WALL'), stat('AISLE')], 4);
    form.originLabel = '厂房西南角柱心';
    form.rows[1].obstacleType = 'wall';
    form.rows[2].widthM = '2.4';
    form.rows[2].allowedModes = ['forklift', 'manual_cart'];
    return form;
  }

  it('合规表单零错误', () => {
    expect(validateMappingForm(baseForm())).toEqual([]);
  });

  it('单位与原点说明必填（系统绝不默认单位）', () => {
    const form = baseForm();
    form.unit = '';
    form.originLabel = '  ';
    const errors = validateMappingForm(form);
    expect(errors.some((item) => item.includes('图纸单位'))).toBe(true);
    expect(errors.some((item) => item.includes('原点说明'))).toBe(true);
  });

  it('基准点坐标必须是数字，旋转角必须在 [-360, 360]', () => {
    const form = baseForm();
    form.dxfX = 'abc';
    form.rotationDeg = '400';
    const errors = validateMappingForm(form);
    expect(errors.some((item) => item.includes('DXF X'))).toBe(true);
    expect(errors.some((item) => item.includes('旋转角'))).toBe(true);
  });

  it('障碍图层必须选类型，通道图层必须给净宽 / 通行方式 / 成本系数', () => {
    const form = baseForm();
    form.rows[1].obstacleType = '';
    form.rows[2].widthM = '0';
    form.rows[2].allowedModes = [];
    form.rows[2].costMultiplier = '0';
    const errors = validateMappingForm(form);
    expect(errors.some((item) => item.includes('障碍类型'))).toBe(true);
    expect(errors.some((item) => item.includes('净宽'))).toBe(true);
    expect(errors.some((item) => item.includes('通行方式'))).toBe(true);
    expect(errors.some((item) => item.includes('成本系数'))).toBe(true);
  });

  it('比例尺核验点必须三项齐全且期望距离大于 0', () => {
    const form = baseForm();
    form.scaleCheckEnabled = true;
    form.dxfX2 = '1000';
    form.dxfY2 = '';
    form.expectedDistanceM = '0';
    const errors = validateMappingForm(form);
    expect(errors.some((item) => item.includes('比例尺核验点'))).toBe(true);
  });

  it('图层不得重复，且必须产生几何或开启底图渲染', () => {
    const duplicated = baseForm();
    duplicated.rows.push({ ...duplicated.rows[0] });
    expect(validateMappingForm(duplicated).some((item) => item.includes('重复'))).toBe(true);

    const empty = emptyMappingForm();
    empty.unit = 'mm';
    empty.originLabel = '原点';
    empty.rows = [{ ...baseForm().rows[0], layer: 'MISC', role: 'ignore' }];
    const errors = validateMappingForm(empty);
    expect(errors.some((item) => item.includes('至少需要一个'))).toBe(true);

    empty.renderFloorplanPng = true;
    expect(validateMappingForm(empty)).toEqual([]);
  });
});

describe('映射表组装与提交体', () => {
  function form() {
    const built = suggestMappingForm([stat('BOUNDARY'), stat('WALL'), stat('AISLE')], 6);
    built.originLabel = '厂房西南角柱心';
    built.dxfX = '0';
    built.dxfY = '0';
    built.worldX = '0';
    built.worldY = '0';
    built.rotationDeg = '90';
    built.rows[1].obstacleType = 'wall';
    built.rows[1].wallThicknessM = '0.2';
    built.rows[2].widthM = '2.4';
    built.rows[2].allowedModes = ['forklift'];
    built.rows[2].oneWay = true;
    built.rows[2].costMultiplier = '1.5';
    built.rows[2].nodeType = 'door';
    built.rows[2].heightLimitM = '3.2';
    built.renderFloorplanPng = true;
    return built;
  }

  it('按角色组装字段，可选字段留空即不提交', () => {
    const payload = toMappingPayload(form());
    expect(payload.unit).toBe('m');
    expect(payload.origin).toEqual({
      label: '厂房西南角柱心',
      dxfX: 0,
      dxfY: 0,
      worldX: 0,
      worldY: 0,
      rotationDeg: 90,
    });
    expect(payload.arcPolicy).toBe('approximate');
    expect(payload.mergePolicy).toBe('replace_mapped');
    expect(payload.renderFloorplanPng).toBe(true);
    expect(payload.scaleCheck).toBeUndefined();

    const [boundary, obstacle, aisle] = payload.layers;
    expect(boundary).toEqual({ layer: 'BOUNDARY', role: 'floor_boundary' });
    expect(obstacle).toEqual({
      layer: 'WALL',
      role: 'obstacle',
      obstacleType: 'wall',
      blocksRouting: true,
      wallThicknessM: 0.2,
    });
    expect(aisle).toEqual({
      layer: 'AISLE',
      role: 'aisle',
      widthM: 2.4,
      allowedModes: ['forklift'],
      oneWay: true,
      costMultiplier: 1.5,
      nodeType: 'door',
      heightLimitM: 3.2,
    });
  });

  it('启用比例尺核验时附带 scaleCheck 三项', () => {
    const built = form();
    built.scaleCheckEnabled = true;
    built.dxfX2 = '10000';
    built.dxfY2 = '0';
    built.expectedDistanceM = '10';
    expect(toMappingPayload(built).scaleCheck).toEqual({
      dxfX2: 10000,
      dxfY2: 0,
      expectedDistanceM: 10,
    });
  });

  it('复用已保存配置时带 sourceDxfSha256 包装（触发指纹一致性人工复核）', () => {
    const built = form();
    expect(toMappingSubmitPayload(built)).not.toHaveProperty('sourceDxfSha256');
    built.reusedSourceDxfSha256 = 'abc123';
    const submit = toMappingSubmitPayload(built) as { mapping: DxfMapping; sourceDxfSha256: string };
    expect(submit.sourceDxfSha256).toBe('abc123');
    expect(submit.mapping.unit).toBe('m');
  });
});

describe('映射配置解析与套用', () => {
  const savedMapping: DxfMapping = {
    unit: 'mm',
    origin: { label: '厂房西南角柱心', dxfX: 0, dxfY: 0, worldX: 0, worldY: 0, rotationDeg: 0 },
    layers: [
      { layer: 'BOUNDARY', role: 'floor_boundary' },
      { layer: 'WALL', role: 'obstacle', obstacleType: 'wall', blocksRouting: true },
      { layer: 'OLD_LAYER', role: 'aisle', widthM: 2, allowedModes: ['forklift'], oneWay: false, costMultiplier: 1 },
    ],
    arcPolicy: 'reject',
    renderFloorplanPng: true,
  };

  it('既接受裸映射表，也接受 #40 保存过的包装配置', () => {
    const raw = parseMappingDocument(JSON.stringify(savedMapping));
    expect(raw.ok).toBe(true);
    if (raw.ok) {
      expect(raw.value.mapping.unit).toBe('mm');
      expect(raw.value.sourceDxfSha256).toBeNull();
    }

    const wrapped = parseMappingDocument(
      JSON.stringify({ mapping: savedMapping, sourceDxfSha256: 'sha-1', createdAt: '2026-12-26' }),
    );
    expect(wrapped.ok).toBe(true);
    if (wrapped.ok) {
      expect(wrapped.value.sourceDxfSha256).toBe('sha-1');
      expect(wrapped.value.mapping.layers).toHaveLength(3);
    }
  });

  it('非法 JSON / 非对象 / 缺字段一律给中文错误', () => {
    expect(parseMappingDocument('{')).toEqual({ ok: false, error: '映射配置不是合法的 JSON 文件。' });
    expect(parseMappingDocument('[]')).toEqual({ ok: false, error: '映射配置必须是 JSON 对象。' });
    const missing = parseMappingDocument(JSON.stringify({ unit: 'mm' }));
    expect(missing.ok).toBe(false);
    if (!missing.ok) expect(missing.error).toContain('layers');
  });

  it('套用已保存配置：丢弃图纸中不存在的图层，图纸新增图层按忽略处理', () => {
    const base = suggestMappingForm([stat('BOUNDARY'), stat('WALL'), stat('NEW')], null);
    const applied = applySavedMapping(
      base,
      { mapping: savedMapping, sourceDxfSha256: 'sha-1' },
      [stat('BOUNDARY'), stat('WALL'), stat('NEW')],
    );
    expect(applied.form.unit).toBe('mm');
    expect(applied.form.arcPolicy).toBe('reject');
    expect(applied.form.renderFloorplanPng).toBe(true);
    expect(applied.form.reusedSourceDxfSha256).toBe('sha-1');
    expect(applied.form.rows.map((row) => row.layer)).toEqual(['BOUNDARY', 'WALL', 'NEW']);
    expect(applied.form.rows[2].role).toBe('ignore');
    expect(applied.warnings.some((item) => item.includes('OLD_LAYER'))).toBe(true);
    expect(applied.warnings.some((item) => item.includes('NEW'))).toBe(true);
  });
});

describe('#38 表单组装', () => {
  const file = new File([new Uint8Array([1, 2, 3])], '车间.dxf', { type: 'application/dxf' });

  it('读取图层清单时只带 file 与 dryRun，不附带 mapping', () => {
    const form = buildDxfImportForm({ file, dryRun: true });
    expect(form.get('dryRun')).toBe('true');
    expect(form.get('file')).toBeInstanceOf(File);
    expect(form.get('mapping')).toBeNull();
    expect(form.get('newScenarioId')).toBeNull();
    expect(form.get('scenarioName')).toBeNull();
  });

  it('预检与落盘附带 mapping（JSON 字符串）与草稿字段', () => {
    const mapping = { unit: 'mm', origin: { label: '原点' }, layers: [] };
    const preview = buildDxfImportForm({ file, dryRun: true, mapping });
    expect(JSON.parse(String(preview.get('mapping')))).toEqual(mapping);
    expect(preview.get('newScenarioId')).toBeNull();

    const adopt = buildDxfImportForm({
      file,
      dryRun: false,
      mapping,
      newScenarioId: 's01_baseline-dxf',
      scenarioName: 's01（DXF 矢量直读）',
    });
    expect(adopt.get('dryRun')).toBe('false');
    expect(adopt.get('newScenarioId')).toBe('s01_baseline-dxf');
    expect(adopt.get('scenarioName')).toBe('s01（DXF 矢量直读）');
  });

  it('空串 / null / undefined 一律不附带 mapping', () => {
    expect(buildDxfImportForm({ file, dryRun: true, mapping: '   ' }).get('mapping')).toBeNull();
    expect(buildDxfImportForm({ file, dryRun: true, mapping: null }).get('mapping')).toBeNull();
    expect(buildDxfImportForm({ file, dryRun: true }).get('mapping')).toBeNull();
  });
});

describe('第三方审计 P2-04：字段名中文化不留多余空格', () => {
  it('带 = 的英文字段名替换后不残留前导空格', () => {
    const text = businessIssueText(
      issue({
        code: 'WALL_OFFSET_APPLIED',
        severity: 'warning',
        layer: 'WALL',
        message: '图层「WALL」的单线墙已按 wallThicknessM=0.2 m 双侧偏置生成 1 段闭合墙体。',
      }),
    );
    expect(text).toContain('已按墙厚 0.2 m');
    expect(text).not.toContain('已按 墙厚');
    expect(findTechLeaks(text)).toEqual([]);
  });

  it('无 = 的英文字段名替换后不残留前导空格', () => {
    const text = businessIssueText(
      issue({
        code: 'ARC_APPROXIMATED',
        severity: 'warning',
        layer: 'WALL',
        message: '净宽 widthM 不足。',
      }),
    );
    expect(text).toContain('净宽');
    expect(text).not.toContain('widthM');
    expect(text).not.toContain(' 净宽');
    expect(text).not.toMatch(/\s{2,}/);
    expect(findTechLeaks(text)).toEqual([]);
  });
});

describe('第三方审计 P2-01：已保存映射下拉不直出技术文件名', () => {
  const saved: DxfSavedMapping = {
    filename: 'dxf_mapping_20261226_101500_ab12cd34.json',
    url: '/api/cases/bm_mfg_wh_01/import/dxf/mappings/dxf_mapping_20261226_101500_ab12cd34.json',
    sourceDxfSha256: null,
    createdAt: '2026-12-26T10:15:00Z',
    layerCount: 6,
    sha256: 'ab12cd34ef567890abcdef1234567890abcdef1234567890abcdef1234567890',
    sizeBytes: 512,
    mapping: null,
  };

  it('业务视角只给序号、图层数与本地化时间', () => {
    const text = savedMappingLabel(saved, 0, false);
    expect(text).toContain('已保存映射 #1');
    expect(text).toContain('6 图层');
    expect(text).not.toContain('dxf_mapping_');
    expect(text).not.toContain('.json');
  });

  it('工程视角附原始文件名与 sha256 短指纹', () => {
    const text = savedMappingLabel(saved, 1, true);
    expect(text).toContain('已保存映射 #2');
    expect(text).toContain(saved.filename);
    expect(text).toContain('ab12cd34');
  });

  it('缺图层数与时间时回退「—」，绝不直出 undefined', () => {
    const text = savedMappingLabel({ ...saved, layerCount: null, createdAt: null }, 0, false);
    expect(text).toContain('已保存映射 #1（— 图层 · —）');
  });
});

describe('第三方审计 P2-04：业务视角单位换算文案', () => {
  it('给出「1 个图纸单位 = X 米（单位）」', () => {
    expect(unitScaleBusinessText(0.001, 'mm')).toBe('1 个图纸单位 = 0.001 米（毫米（mm））');
    expect(unitScaleBusinessText(1, 'm')).toBe('1 个图纸单位 = 1 米（米（m））');
  });

  it('比例系数缺失时回退纯单位说明，不编造数值', () => {
    expect(unitScaleBusinessText(null, 'mm')).toBe('毫米（mm）');
    expect(unitScaleBusinessText(undefined, null)).toBe('未选择');
  });
});
