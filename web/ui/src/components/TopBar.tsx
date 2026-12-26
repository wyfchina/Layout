import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  ChevronDown,
  Copy,
  Download,
  FileDown,
  FilePlus,
  FileSpreadsheet,
  ImageDown,
  Lock,
  Save,
  Trash2,
} from 'lucide-react';
import { useMemo } from 'react';

import { api } from '../api/client';
import { canSave, useWorkbench } from '../store/useWorkbench';
import { authorityLabel, fmt, scenarioTypeLabel } from '../utils/labels';

function downloadJson(filename: string, payload: unknown): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/** 触发后端 attachment 直链下载（模板等二进制文件，不进内存） */
function downloadUrl(url: string, filename: string): void {
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export function TopBar() {
  const cases = useWorkbench((s) => s.cases);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const caseId = useWorkbench((s) => s.caseId);
  const selectCase = useWorkbench((s) => s.selectCase);
  const scenario = useWorkbench((s) => s.scenario);
  const scenarioId = useWorkbench((s) => s.scenarioId);
  const evaluation = useWorkbench((s) => s.evaluation);
  const comparison = useWorkbench((s) => s.comparison);
  const viewMode = useWorkbench((s) => s.viewMode);
  const dirty = useWorkbench((s) => s.dirty);
  const saving = useWorkbench((s) => s.saving);
  const mutating = useWorkbench((s) => s.mutating);
  const saveAllowed = useWorkbench(canSave);
  const previewPending = useWorkbench((s) => s.previewPending);
  const setViewMode = useWorkbench((s) => s.setViewMode);
  const selectScenario = useWorkbench((s) => s.selectScenario);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);
  const save = useWorkbench((s) => s.save);
  const exportHtml = useWorkbench((s) => s.exportHtml);
  const exportCanvasSvg = useWorkbench((s) => s.exportCanvasSvg);
  const pushToast = useWorkbench((s) => s.pushToast);
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const setDxfExportOpen = useWorkbench((s) => s.setDxfExportOpen);

  const caseName = useMemo(() => {
    const meta = caseDetail?.caseMeta;
    const name = meta && typeof meta.caseName === 'string' ? meta.caseName : null;
    return name ?? caseId ?? '未选择案例';
  }, [caseDetail, caseId]);

  const scenarios = caseDetail?.scenarios ?? [];
  const isReadOnly = scenario?.isReadOnly ?? true;
  // 仅「仅存在于工作区的自建案例」才允许删除；只读基准 / 示例不显示危险项
  const currentCase = cases.find((item) => item.caseId === caseId) ?? null;
  const isWorkspaceCase = Boolean(
    currentCase && currentCase.source === 'workspace' && !currentCase.isReadOnly,
  );
  const statusClass = isReadOnly ? 'readonly' : dirty ? 'dirty' : 'saved';
  const statusText = isReadOnly
    ? '只读基准'
    : dirty
      ? `草稿 · 有未保存改动${previewPending ? ' · 重算中' : ''}`
      : '草稿 · 已保存';

  const handleDownloadReceipt = () => {
    if (!evaluation || !scenarioId) {
      pushToast('当前没有可下载的计算回执', 'warn');
      return;
    }
    downloadJson(`${scenarioId}-receipt.json`, evaluation.receipt);
    pushToast('已下载当前计算回执（JSON）', 'ok');
  };

  const handleCopySummary = async () => {
    if (!comparison) {
      pushToast('多方案对比尚未加载完成', 'warn');
      return;
    }
    const lines = comparison.scenarios.map((row) => {
      const rank = row.isEligibleForRanking
        ? row.compareRankPrPct === null
          ? '未参与排名'
          : `排名得分 ${fmt(row.compareRankPrPct, 2)}%`
        : '不合格（不参与排名）';
      return [
        `【${row.scenarioName}】`,
        `  实际搬运总距离：${fmt(row.metrics.tvdActualPr, 1)} m/日`,
        `  通道利用效率：${fmt(row.metrics.aisleEffectivenessPrPct, 2)}%`,
        `  年化运行成本：${fmt(row.metrics.annualOpex, 0)} 元/年`,
        `  硬约束违约 ${row.kpiCounts.hardGateViolations} 条 / 预警 ${row.kpiCounts.warningViolations} 条 / 断路 ${row.kpiCounts.unreachableFlows} 条`,
        `  ${rank}`,
      ].join('\n');
    });
    const text = [`案例：${comparison.caseName}`, `排名口径：${comparison.rankingRule}`, ...lines].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      pushToast('已复制多方案摘要到剪贴板', 'ok');
    } catch {
      pushToast('浏览器未授权剪贴板写入，请改用导出 HTML 报告', 'warn');
    }
  };

  return (
    <header className="topbar">
      <div className="breadcrumb">
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button
              type="button"
              className="case-title"
              title={caseName}
              aria-label="切换案例"
              style={{ border: 'none', background: 'transparent', cursor: 'pointer', padding: 0 }}
            >
              {caseName}
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content className="dropdown-menu" sideOffset={5} align="start">
              {cases.map((item) => (
                <DropdownMenu.Item
                  key={item.caseId}
                  className={`dropdown-item${item.caseId === caseId ? ' active' : ''}`}
                  onSelect={() => void selectCase(item.caseId)}
                >
                  <span>{item.caseName}</span>
                  <span className="sub">
                    {item.isReadOnly ? '只读基准' : '含草稿工作区'} · {item.scenarioCount} 个情景
                  </span>
                </DropdownMenu.Item>
              ))}
              <DropdownMenu.Separator className="dropdown-sep" />
              <DropdownMenu.Item
                className="dropdown-item row"
                onSelect={() => setCaseDialog('new')}
              >
                <FilePlus size={14} />
                <span>新建空白案例</span>
              </DropdownMenu.Item>
              <DropdownMenu.Item
                className="dropdown-item row"
                onSelect={() => setCaseDialog('import')}
              >
                <FileSpreadsheet size={14} />
                <span>导入 Excel / CDM_UNS 数据</span>
              </DropdownMenu.Item>
              <DropdownMenu.Item
                className="dropdown-item row"
                onSelect={() => {
                  downloadUrl(api.excelTemplateUrl(true), 'layout-import-template.xlsx');
                  pushToast('正在下载 6 页签中文导入模板', 'info');
                }}
              >
                <FileDown size={14} />
                <span>下载 Excel 导入模板（6 页签）</span>
              </DropdownMenu.Item>
              {isWorkspaceCase ? (
                <DropdownMenu.Item
                  className="dropdown-item row danger"
                  onSelect={() => setCaseDialog('delete')}
                >
                  <Trash2 size={14} />
                  <span>删除当前自建案例</span>
                </DropdownMenu.Item>
              ) : null}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
        <span className="crumb-sep">›</span>

        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button type="button" className="scenario-btn" aria-label="切换情景">
              {isReadOnly ? <Lock size={13} /> : null}
              <span className="lbl">
                {scenario?.scenarioMeta.scenarioName ?? scenarioId ?? '加载中...'}
              </span>
              <ChevronDown size={14} />
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content className="dropdown-menu" sideOffset={5} align="start">
              {scenarios.map((item) => (
                <DropdownMenu.Item
                  key={item.scenarioId}
                  className={`dropdown-item${item.scenarioId === scenarioId ? ' active' : ''}`}
                  onSelect={() => void selectScenario(item.scenarioId)}
                >
                  <span>
                    {item.isReadOnly ? '🔒 ' : '✎ '}
                    {item.scenarioName}
                  </span>
                  <span className="sub">
                    {scenarioTypeLabel(item.scenarioType)} · {authorityLabel(item.authorityStatus)} ·{' '}
                    {item.isReadOnly ? '只读' : '草稿'}
                  </span>
                </DropdownMenu.Item>
              ))}
              {/* 仅工作区草稿情景可删；只读基准与示例不显示危险项（要删其他草稿先切过去） */}
              {!isReadOnly && scenarioId ? (
                <>
                  <DropdownMenu.Separator className="dropdown-sep" />
                  <DropdownMenu.Item
                    className="dropdown-item row danger"
                    onSelect={() => setCaseDialog('deleteScenario')}
                  >
                    <Trash2 size={14} />
                    <span>删除当前草稿情景</span>
                  </DropdownMenu.Item>
                </>
              ) : null}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>

        <span className={`status-pill ${statusClass}`}>
          <span className="status-dot" />
          <span>{statusText}</span>
        </span>
      </div>

      <div className="segmented" role="tablist" aria-label="视图视角切换">
        <button
          type="button"
          role="tab"
          aria-selected={viewMode === 'business'}
          className={viewMode === 'business' ? 'active' : undefined}
          onClick={() => setViewMode('business')}
        >
          业务视角
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={viewMode === 'engineering'}
          className={viewMode === 'engineering' ? 'active' : undefined}
          onClick={() => setViewMode('engineering')}
        >
          工程视角
        </button>
      </div>

      <button type="button" className="btn" onClick={() => setCloneOpen(true)}>
        <Copy size={14} />
        <span>克隆为草稿</span>
      </button>

      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button type="button" className="btn">
            <Download size={14} />
            <span>导出</span>
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="dropdown-menu right" sideOffset={5} align="end">
            <DropdownMenu.Item
              className="dropdown-item row"
              onSelect={() => setDxfExportOpen(true)}
            >
              <FileDown size={14} />
              <span>导出分层 DXF 工程图…</span>
            </DropdownMenu.Item>
            <DropdownMenu.Separator className="dropdown-sep" />
            <DropdownMenu.Item className="dropdown-item row" onSelect={exportHtml}>
              <FileDown size={14} />
              <span>导出多方案对比报告（HTML）</span>
            </DropdownMenu.Item>
            <DropdownMenu.Item className="dropdown-item row" onSelect={exportCanvasSvg}>
              <ImageDown size={14} />
              <span>导出当前画布矢量图（SVG）</span>
            </DropdownMenu.Item>
            <DropdownMenu.Item className="dropdown-item row" onSelect={handleDownloadReceipt}>
              <Download size={14} />
              <span>下载当前计算回执（JSON）</span>
            </DropdownMenu.Item>
            <DropdownMenu.Item
              className="dropdown-item row"
              onSelect={() => void handleCopySummary()}
            >
              <Copy size={14} />
              <span>复制多方案摘要（文本）</span>
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>

      <button
        type="button"
        className="btn btn-primary"
        disabled={!saveAllowed}
        title={
          isReadOnly
            ? '基准方案为只读，请先点击“克隆为草稿”后再保存'
            : mutating
              ? '元素增删进行中，请稍候再保存'
              : saving
                ? '正在保存草稿布局…'
                : dirty
                  ? '保存草稿布局并写入计算回执'
                  : '当前没有未保存改动'
        }
        onClick={() => {
          if (saveAllowed) void save();
        }}
      >
        <Save size={14} />
        <span>{saving ? '保存中…' : '保存'}</span>
      </button>
    </header>
  );
}
