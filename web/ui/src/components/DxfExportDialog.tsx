/**
 * 阶段 5A-2 任务2：分层 DXF 工程图纸导出弹窗（#42）。
 * - 打开时调用 #35 探测 dxfExport.available，不可用时给出中文安装提示并禁用下载；
 * - 支持 3 种图种、导出单位、搬迁对比基准与可选图层白名单；
 * - 明确展示权威状态提示：未批准草稿将在图签中标明，不会伪装成正式施工图；
 * - 业务视角只出中文层名与中文原因，工程视角才附 LAYOUT-* 与原始错误码。
 */

import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { DxfExportPreset, DxfExportUnit } from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { authorityLabel, scenarioTypeLabel } from '../utils/labels';
import {
  defaultLayerSelection,
  DXF_EXPORT_PRESETS,
  DXF_PRESET_LAYERS,
  exportUnitLabel,
  layerDisplayText,
  layerOptionsForPreset,
  presetLabel,
  presetNeedsBaseline,
} from '../utils/stage5a';

interface CapabilityState {
  status: 'loading' | 'ready' | 'error';
  available: boolean;
  version: string | null;
  reason: string | null;
}

const UNAVAILABLE_HINT =
  '当前环境未安装 DXF 导出引擎，无法导出工程图纸。请先安装导出依赖后重试。';

function exportErrorText(error: unknown): { text: string; code: string | null } {
  if (error instanceof ApiError) {
    if (error.errorCode === 'DXF_ENGINE_UNAVAILABLE') {
      return { text: '导出引擎不可用：请先安装 DXF 导出依赖后重试。', code: error.errorCode };
    }
    if (error.errorCode === 'BASELINE_REQUIRED') {
      return { text: '设备搬迁对比图必须指定一个基线情景。', code: error.errorCode };
    }
    if (error.errorCode === 'CONTRACT_VIOLATION') {
      return { text: `导出参数不合法：${error.message}`, code: error.errorCode };
    }
    return { text: error.message, code: error.errorCode };
  }
  return { text: error instanceof Error ? error.message : '导出失败', code: null };
}

export function DxfExportDialog() {
  const open = useWorkbench((s) => s.dxfExportOpen);
  const setOpen = useWorkbench((s) => s.setDxfExportOpen);
  const caseId = useWorkbench((s) => s.caseId);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const scenario = useWorkbench((s) => s.scenario);
  const viewMode = useWorkbench((s) => s.viewMode);
  const pushToast = useWorkbench((s) => s.pushToast);

  const isEngineering = viewMode === 'engineering';
  const scenarios = useMemo(() => caseDetail?.scenarios ?? [], [caseDetail]);
  const defaultBaselineId = useMemo(
    () => scenarios.find((item) => item.scenarioType === 'baseline')?.scenarioId ?? '',
    [scenarios],
  );

  const [preset, setPreset] = useState<DxfExportPreset>('layout');
  const [exportUnit, setExportUnit] = useState<DxfExportUnit>('mm');
  const [baselineId, setBaselineId] = useState('');
  const [selectedLayers, setSelectedLayers] = useState<string[]>(() =>
    defaultLayerSelection('layout'),
  );
  const [capability, setCapability] = useState<CapabilityState>({
    status: 'loading',
    available: false,
    version: null,
    reason: null,
  });
  const [busy, setBusy] = useState(false);
  const [lastError, setLastError] = useState<{ text: string; code: string | null } | null>(null);

  // 打开弹窗时重置选项并探测导出能力
  useEffect(() => {
    if (!open) return;
    setPreset('layout');
    setExportUnit('mm');
    setBaselineId(defaultBaselineId);
    setSelectedLayers(defaultLayerSelection('layout'));
    setLastError(null);
    let cancelled = false;
    setCapability({ status: 'loading', available: false, version: null, reason: null });
    void api
      .getSolverCapabilities()
      .then((caps) => {
        if (cancelled) return;
        const probe = caps.dxfExport;
        setCapability({
          status: 'ready',
          available: probe?.available === true,
          version: probe?.version ?? null,
          reason: probe?.reason ?? null,
        });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setCapability({
          status: 'error',
          available: false,
          version: null,
          reason: error instanceof Error ? error.message : '能力探测失败',
        });
      });
    return () => {
      cancelled = true;
    };
  }, [open, defaultBaselineId]);

  // 切换图种时重置为该图种默认图层
  useEffect(() => {
    setSelectedLayers(defaultLayerSelection(preset));
  }, [preset]);

  const layerOptions = useMemo(() => layerOptionsForPreset(preset), [preset]);
  const selectedSet = useMemo(() => new Set(selectedLayers), [selectedLayers]);
  const isDefaultLayers = useMemo(() => {
    const defaults = DXF_PRESET_LAYERS[preset];
    return (
      selectedLayers.length === defaults.length && defaults.every((name) => selectedSet.has(name))
    );
  }, [preset, selectedLayers, selectedSet]);

  const toggleLayer = (name: string) => {
    setSelectedLayers((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name],
    );
  };

  const authority = scenario?.scenarioMeta.authorityStatus ?? null;
  const authorityText = authorityLabel(authority);
  const needsBaseline = presetNeedsBaseline(preset);
  const canExport =
    capability.status === 'ready' &&
    capability.available &&
    selectedLayers.length > 0 &&
    !busy &&
    Boolean(caseId) &&
    Boolean(scenarioId);

  const handleExport = async () => {
    if (!caseId || !scenarioId) return;
    setBusy(true);
    setLastError(null);
    try {
      const result = await api.exportDxf(caseId, scenarioId, {
        preset,
        exportUnit,
        baselineScenarioId: needsBaseline ? baselineId || null : null,
        // 默认全选时交由后端按图种默认图层导出，避免前端与后端图层清单漂移
        includeLayers: isDefaultLayers ? null : [...selectedLayers],
      });
      pushToast(
        isEngineering ? `已开始下载分层 DXF 图纸：${result.filename}` : '已开始下载分层 DXF 图纸',
        'ok',
      );
    } catch (error) {
      const detail = exportErrorText(error);
      setLastError(detail);
      pushToast(`DXF 导出失败：${detail.text}`, 'bad');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>导出分层 DXF 工程图</h3>
            </Dialog.Title>
          </div>

          <div className="modal-body">
            <p className="panel-lead">
              导出 AutoCAD R2010 ASCII DXF，按标准图层分层，可在 AutoCAD、浩辰 CAD 与中望 CAD
              中按层开关并二次编辑。导出为只读动作，不写盘、不改动任何数据。
            </p>

            {/* 能力探测 */}
            {capability.status === 'loading' ? (
              <p className="page-note">正在探测导出引擎可用性…</p>
            ) : null}
            {capability.status !== 'loading' && !capability.available ? (
              <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)' }}>
                <div className="rule-card-head">
                  <span>导出引擎不可用</span>
                  <span
                    className="mini-pill"
                    style={{ background: 'var(--color-bad-bg)', color: 'var(--color-bad-text)' }}
                  >
                    已禁用下载
                  </span>
                </div>
                <div className="tri-part">
                  <div className="k">安装提示</div>
                  <div className="v">{capability.reason || UNAVAILABLE_HINT}</div>
                </div>
                {isEngineering && capability.status === 'error' ? (
                  <details className="tech-fold">
                    <summary>工程视角：能力探测原始报文</summary>
                    <div className="code-block">{capability.reason ?? '—'}</div>
                  </details>
                ) : null}
              </div>
            ) : null}

            {/* 图种 */}
            <div className="panel-card" style={{ marginTop: 10 }}>
              <h3>图种</h3>
              <div className="dxf-modes">
                {DXF_EXPORT_PRESETS.map((item) => (
                  <label className="layer-row" key={item.key}>
                    <input
                      type="radio"
                      name="dxf-export-preset"
                      checked={preset === item.key}
                      onChange={() => setPreset(item.key)}
                    />
                    <span>{item.label}</span>
                  </label>
                ))}
              </div>
              <p className="page-note">
                {DXF_EXPORT_PRESETS.find((item) => item.key === preset)?.hint ?? ''}
              </p>
            </div>

            {/* 导出单位 */}
            <div className="panel-card" style={{ marginTop: 10 }}>
              <h3>导出单位</h3>
              <div className="dxf-modes">
                {(['mm', 'm'] as const).map((unit) => (
                  <label className="layer-row" key={unit}>
                    <input
                      type="radio"
                      name="dxf-export-unit"
                      checked={exportUnit === unit}
                      onChange={() => setExportUnit(unit)}
                    />
                    <span>{exportUnitLabel(unit)}</span>
                  </label>
                ))}
              </div>
              <p className="page-note">
                {exportUnit === 'mm'
                  ? '1 个图纸单位 = 1 毫米，适合设计院底图接续'
                  : '1 个图纸单位 = 1 米，与平台米制坐标 1:1 对应'}
              </p>
            </div>

            {/* 搬迁对比基准 */}
            {needsBaseline ? (
              <div className="panel-card" style={{ marginTop: 10 }}>
                <h3>搬迁对比基准</h3>
                <div className="field">
                  <label htmlFor="dxf-export-baseline">基准情景</label>
                  <select
                    id="dxf-export-baseline"
                    value={baselineId}
                    onChange={(event) => setBaselineId(event.target.value)}
                  >
                    <option value="">自动选择案例基线</option>
                    {scenarios.map((item) => (
                      <option key={item.scenarioId} value={item.scenarioId}>
                        {`${item.scenarioName}（${scenarioTypeLabel(item.scenarioType)} · ${authorityLabel(item.authorityStatus)}）`}
                      </option>
                    ))}
                  </select>
                </div>
                <p className="page-note">
                  搬迁图会叠加基准情景的原位虚线轮廓与搬迁位移箭头；案例内没有基线情景时需手动指定。
                </p>
              </div>
            ) : null}

            {/* 图层白名单 */}
            <div className="panel-card" style={{ marginTop: 10 }}>
              <h3>{`导出图层（已选 ${selectedLayers.length} / ${layerOptions.length}）`}</h3>
              <div className="dxf-modes">
                {layerOptions.map((layer) => (
                  <label className="layer-row" key={layer.name} title={layer.content}>
                    <input
                      type="checkbox"
                      checked={selectedSet.has(layer.name)}
                      onChange={() => toggleLayer(layer.name)}
                    />
                    <span>{layerDisplayText(layer.name, isEngineering)}</span>
                  </label>
                ))}
              </div>
              <div className="chip-row" style={{ marginTop: 8 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => setSelectedLayers(defaultLayerSelection(preset))}
                >
                  恢复默认
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => setSelectedLayers(layerOptions.map((item) => item.name))}
                >
                  全选
                </button>
              </div>
              {selectedLayers.length === 0 ? (
                <p className="page-note" style={{ color: 'var(--color-bad)' }}>
                  至少保留 1 个图层才能导出。
                </p>
              ) : (
                <p className="page-note">
                  {isDefaultLayers
                    ? `当前按「${presetLabel(preset)}」默认图层导出。`
                    : '已按自定义白名单裁剪图层，未选图层不会出现在图纸中。'}
                </p>
              )}
            </div>

            {/* 权威状态提示 */}
            <div className="panel-card" style={{ marginTop: 10 }}>
              <h3>权威状态提示</h3>
              <p className="page-note" style={{ margin: 0 }}>
                {`当前情景权威状态：${authorityText}。未批准草稿将在图签中标明，不会伪装成正式施工图。`}
              </p>
              {isEngineering && authority ? (
                <details className="tech-fold">
                  <summary>工程视角：原始权威状态与格式标识</summary>
                  <div className="code-block">{`authorityStatus = ${authority} · AC1024 (R2010) · $INSUNITS = ${exportUnit === 'mm' ? 4 : 6}`}</div>
                </details>
              ) : null}
            </div>

            {lastError ? (
              <div className="rule-card" style={{ borderLeftColor: 'var(--color-bad)', marginTop: 10 }}>
                <div className="rule-card-head">
                  <span>导出失败</span>
                  <span
                    className="mini-pill"
                    style={{ background: 'var(--color-bad-bg)', color: 'var(--color-bad-text)' }}
                  >
                    未生成文件
                  </span>
                </div>
                <div className="tri-part">
                  <div className="k">原因</div>
                  <div className="v">{lastError.text}</div>
                </div>
                {isEngineering && lastError.code ? (
                  <details className="tech-fold">
                    <summary>工程视角：原始错误码</summary>
                    <div className="code-block">{lastError.code}</div>
                  </details>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="modal-foot">
            <Dialog.Close asChild>
              <button type="button" className="btn btn-ghost" disabled={busy}>
                关闭
              </button>
            </Dialog.Close>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!canExport}
              title={
                capability.status === 'ready' && !capability.available
                  ? '导出引擎不可用，请先安装导出依赖'
                  : selectedLayers.length === 0
                    ? '至少保留 1 个图层'
                    : '按当前选项导出 DXF 工程图'
              }
              onClick={() => void handleExport()}
            >
              {busy ? '导出中…' : '导出 DXF'}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
