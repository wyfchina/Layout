import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type MouseEvent } from 'react';

import { FilePickerField } from './FilePickerField';
import { api, ApiError } from '../api/client';
import type { CalibrationPoint } from '../api/types';
import { useWorkbench } from '../store/useWorkbench';
import { computeBackgroundTransform } from '../utils/coords';
import { fmt } from '../utils/labels';

const MAX_FILE_BYTES = 10 * 1024 * 1024;
const ALLOWED_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp'];
const DEFAULT_OPACITY_PCT = 35;

type DraftPoint = CalibrationPoint;

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return '未知错误';
}

function extensionOf(name: string): string {
  const index = name.lastIndexOf('.');
  return index >= 0 ? name.slice(index).toLowerCase() : '';
}

function emptyPoint(): DraftPoint {
  return { pixelX: 0, pixelY: 0, worldX: 0, worldY: 0 };
}

/**
 * 底图垫图上传与两点校准弹窗（阶段 4A-2）。
 * 流程：上传底图 → 依次点选 2 个标定点 → 填写两点世界坐标（或用标尺距离自动填入点 2）
 * → 实时回显比例尺与覆盖范围 → 应用到底图（写入草稿 layout.backgroundLayer，保存后落盘）。
 */
export function FloorplanDialog() {
  const open = useWorkbench((s) => s.floorplanOpen);
  const setFloorplanOpen = useWorkbench((s) => s.setFloorplanOpen);
  const caseId = useWorkbench((s) => s.caseId);
  const background = useWorkbench((s) => s.layout?.backgroundLayer ?? null);
  const isReadOnly = useWorkbench((s) => s.scenario?.isReadOnly ?? true);
  const setBackgroundLayer = useWorkbench((s) => s.setBackgroundLayer);
  const clearBackgroundLayer = useWorkbench((s) => s.clearBackgroundLayer);
  const setCloneOpen = useWorkbench((s) => s.setCloneOpen);
  const setCaseDialog = useWorkbench((s) => s.setCaseDialog);
  const pushToast = useWorkbench((s) => s.pushToast);

  const imageRef = useRef<HTMLImageElement>(null);

  const [sourceUri, setSourceUri] = useState<string | null>(null);
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);
  const [points, setPoints] = useState<DraftPoint[]>([emptyPoint(), emptyPoint()]);
  const [placed, setPlaced] = useState<boolean[]>([false, false]);
  const [nextIndex, setNextIndex] = useState<number>(0);
  const [rulerAxis, setRulerAxis] = useState<'horizontal' | 'vertical'>('horizontal');
  const [rulerDistance, setRulerDistance] = useState<string>('');
  const [opacityPct, setOpacityPct] = useState<number>(DEFAULT_OPACITY_PCT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pickedName, setPickedName] = useState<string | null>(null);

  // 打开弹窗时回填已有底图，便于重新校准
  useEffect(() => {
    if (!open) return;
    setError(null);
    setBusy(false);
    setRulerDistance('');
    if (background) {
      setSourceUri(background.sourceUri);
      setPoints([
        { ...background.calibrationPoints[0] },
        { ...background.calibrationPoints[1] },
      ]);
      setPlaced([true, true]);
      setNextIndex(0);
      setOpacityPct(Math.round((background.opacity ?? 0.35) * 100));
    } else {
      setSourceUri(null);
      setNatural(null);
      setPoints([emptyPoint(), emptyPoint()]);
      setPlaced([false, false]);
      setNextIndex(0);
      setOpacityPct(DEFAULT_OPACITY_PCT);
    }
  }, [open, background]);

  // 底图自然尺寸（校准矩阵与覆盖范围都依赖它）
  useEffect(() => {
    if (!open || !sourceUri) return;
    let cancelled = false;
    const image = new Image();
    image.onload = () => {
      if (!cancelled) setNatural({ w: image.naturalWidth, h: image.naturalHeight });
    };
    image.onerror = () => {
      if (!cancelled) {
        setNatural(null);
        setError('底图加载失败，请重新上传');
      }
    };
    image.src = sourceUri;
    return () => {
      cancelled = true;
    };
  }, [open, sourceUri]);

  const bothPlaced = placed[0] && placed[1];

  const transformResult = useMemo(() => {
    if (!natural || !bothPlaced) return null;
    return computeBackgroundTransform(points, natural.w, natural.h);
  }, [natural, bothPlaced, points]);

  const handleUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    setPickedName(file ? file.name : null);
    if (!file || !caseId) return;
    const ext = extensionOf(file.name);
    if (!ALLOWED_EXTENSIONS.includes(ext)) {
      setError('仅支持 PNG / JPEG / WebP 底图（.png / .jpg / .jpeg / .webp）');
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setError('底图大小不能超过 10 MB');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const uploaded = await api.uploadFloorplan(caseId, file);
      setSourceUri(uploaded.url);
      setNatural({ w: uploaded.widthPx, h: uploaded.heightPx });
      // 换图后旧标定点不再可信，清空重选
      setPoints([emptyPoint(), emptyPoint()]);
      setPlaced([false, false]);
      setNextIndex(0);
      pushToast('底图已上传，请依次点选 2 个标定点', 'ok');
    } catch (uploadError) {
      setError(`上传失败：${errorText(uploadError)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleImageClick = (event: MouseEvent<HTMLImageElement>) => {
    const element = imageRef.current;
    if (!element || !natural || isReadOnly) return;
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const pixelX = ((event.clientX - rect.left) / rect.width) * natural.w;
    const pixelY = ((event.clientY - rect.top) / rect.height) * natural.h;
    setPoints((previous) => {
      const next = previous.map((point, index) =>
        index === nextIndex
          ? { ...point, pixelX: Math.round(pixelX * 100) / 100, pixelY: Math.round(pixelY * 100) / 100 }
          : point,
      );
      return next;
    });
    setPlaced((previous) => previous.map((flag, index) => (index === nextIndex ? true : flag)));
    setNextIndex((index) => (index + 1) % 2);
    setError(null);
  };

  const updateWorld = (index: number, axis: 'worldX' | 'worldY', value: number) => {
    setPoints((previous) =>
      previous.map((point, item) =>
        item === index && Number.isFinite(value) ? { ...point, [axis]: value } : point,
      ),
    );
  };

  // 标尺：点 1 → 点 2 的真实水平 / 垂直距离，自动填入点 2 世界坐标
  const applyRuler = (distance: number, axis: 'horizontal' | 'vertical') => {
    if (!Number.isFinite(distance)) return;
    setPoints((previous) => {
      const next = [...previous];
      const [first, second] = next;
      next[1] = {
        ...second,
        worldX: axis === 'horizontal' ? first.worldX + distance : first.worldX,
        worldY: axis === 'vertical' ? first.worldY + distance : first.worldY,
      };
      return next;
    });
  };

  const handleApply = () => {
    if (!sourceUri || !transformResult || !transformResult.ok) return;
    setBackgroundLayer({
      sourceUri,
      calibrationPoints: [{ ...points[0] }, { ...points[1] }],
      opacity: Math.min(100, Math.max(0, opacityPct)) / 100,
    });
    pushToast('底图已应用到画布（草稿态，Ctrl+S 保存后落盘）', 'ok');
    setFloorplanOpen(false);
  };

  const handleRemove = () => {
    clearBackgroundLayer();
    setFloorplanOpen(false);
  };

  return (
    <Dialog.Root open={open} onOpenChange={setFloorplanOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined} style={{ width: 760 }}>
          <div className="modal-head">
            <Dialog.Title asChild>
              <h3>底图垫图与两点校准</h3>
            </Dialog.Title>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setFloorplanOpen(false)}
            >
              关闭
            </button>
          </div>

          <div className="modal-body">
            {isReadOnly ? (
              <div className="panel-lead" style={{ marginBottom: 10 }}>
                当前为只读基准案例，不可上传或校准底图。请先「克隆为草稿」或「新建空白案例」，再回到这里上传底图。
                <div className="chip-row" style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setFloorplanOpen(false);
                      setCloneOpen(true);
                    }}
                  >
                    克隆为草稿
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setFloorplanOpen(false);
                      setCaseDialog('new');
                    }}
                  >
                    新建空白案例
                  </button>
                </div>
              </div>
            ) : (
              <p className="panel-lead">
                底图只用于对照描图，不参与几何碰撞与寻路计算。点选图上两个已知真实尺寸的端点并填写世界坐标，即可确定比例尺与朝向。
              </p>
            )}

            {!isReadOnly ? (
              <div className="field" style={{ marginBottom: 10 }}>
                <FilePickerField
                  label="上传底图（PNG / JPEG / WebP，≤ 10 MB）"
                  id="floorplan-file"
                  accept=".png,.jpg,.jpeg,.webp"
                  disabled={busy}
                  fileName={pickedName}
                  onChange={(event) => void handleUpload(event)}
                />
              </div>
            ) : null}

            {sourceUri ? (
              <div
                style={{
                  position: 'relative',
                  border: '1px solid var(--color-border)',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--color-surface)',
                  padding: 8,
                  marginBottom: 10,
                }}
              >
                <img
                  ref={imageRef}
                  src={sourceUri}
                  alt="底图预览"
                  onClick={handleImageClick}
                  style={{
                    display: 'block',
                    width: '100%',
                    height: 'auto',
                    cursor: isReadOnly ? 'default' : 'crosshair',
                  }}
                />
                {natural
                  ? points.map((point, index) =>
                      placed[index] ? (
                        <span
                          key={index}
                          style={{
                            position: 'absolute',
                            left: `calc(${(point.pixelX / natural.w) * 100}% + 8px)`,
                            top: `calc(${(point.pixelY / natural.h) * 100}% + 8px)`,
                            width: 14,
                            height: 14,
                            marginLeft: -7,
                            marginTop: -7,
                            borderRadius: '50%',
                            border: '2px solid var(--color-surface)',
                            background: index === 0 ? 'var(--color-bad)' : 'var(--color-primary)',
                            boxShadow: 'var(--shadow-sm)',
                            pointerEvents: 'none',
                          }}
                          title={index === 0 ? '标定点 1' : '标定点 2'}
                        />
                      ) : null,
                    )
                  : null}
              </div>
            ) : (
              <div
                style={{
                  border: '1px dashed var(--color-border)',
                  borderRadius: 'var(--radius-md)',
                  padding: 16,
                  marginBottom: 10,
                  color: 'var(--color-text-muted)',
                  fontSize: 12,
                }}
              >
                尚未上传底图。上传后在此处预览并点选标定点。
              </div>
            )}

            {sourceUri && !isReadOnly ? (
              <>
                <div className="form-row">
                  <div className="field">
                    <label htmlFor="calib-p1-x">标定点 1 · 世界 X (m)</label>
                    <input
                      id="calib-p1-x"
                      type="number"
                      step={0.1}
                      value={points[0].worldX}
                      onChange={(event) => updateWorld(0, 'worldX', Number(event.target.value))}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="calib-p1-y">标定点 1 · 世界 Y (m)</label>
                    <input
                      id="calib-p1-y"
                      type="number"
                      step={0.1}
                      value={points[0].worldY}
                      onChange={(event) => updateWorld(0, 'worldY', Number(event.target.value))}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="calib-p2-x">标定点 2 · 世界 X (m)</label>
                    <input
                      id="calib-p2-x"
                      type="number"
                      step={0.1}
                      value={points[1].worldX}
                      onChange={(event) => updateWorld(1, 'worldX', Number(event.target.value))}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="calib-p2-y">标定点 2 · 世界 Y (m)</label>
                    <input
                      id="calib-p2-y"
                      type="number"
                      step={0.1}
                      value={points[1].worldY}
                      onChange={(event) => updateWorld(1, 'worldY', Number(event.target.value))}
                    />
                  </div>
                </div>

                <div className="form-row">
                  <div className="field">
                    <label htmlFor="calib-ruler-axis">快捷标尺方向（点 1 → 点 2）</label>
                    <select
                      id="calib-ruler-axis"
                      value={rulerAxis}
                      onChange={(event) =>
                        setRulerAxis(event.target.value === 'vertical' ? 'vertical' : 'horizontal')
                      }
                    >
                      <option value="horizontal">水平（+X 方向）</option>
                      <option value="vertical">垂直（+Y 方向）</option>
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="calib-ruler-distance">真实距离 (m)</label>
                    <input
                      id="calib-ruler-distance"
                      type="number"
                      step={0.1}
                      min={0}
                      placeholder="例如 12.5"
                      value={rulerDistance}
                      onChange={(event) => {
                        const text = event.target.value;
                        setRulerDistance(text);
                        const value = Number(text);
                        if (text.trim() !== '' && Number.isFinite(value)) {
                          applyRuler(value, rulerAxis);
                        }
                      }}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="calib-opacity">{`透明度 ${opacityPct}%`}</label>
                    <input
                      id="calib-opacity"
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      value={opacityPct}
                      onChange={(event) => setOpacityPct(Number(event.target.value))}
                    />
                  </div>
                </div>

                <div className="chip-row">
                  <button
                    type="button"
                    className="chip"
                    onClick={() => {
                      setPoints([emptyPoint(), emptyPoint()]);
                      setPlaced([false, false]);
                      setNextIndex(0);
                      setRulerDistance('');
                    }}
                  >
                    清空标定点重新点选
                  </button>
                  <span style={{ fontSize: 11.5, color: 'var(--color-text-muted)' }}>
                    {`下一次点击将写入标定点 ${nextIndex + 1}（红 = 点 1，蓝 = 点 2）`}
                  </span>
                </div>
              </>
            ) : null}

            {sourceUri && natural ? (
              transformResult && transformResult.ok ? (
                <div
                  style={{
                    marginTop: 8,
                    fontSize: 12,
                    color: 'var(--color-ok-text)',
                    background: 'var(--color-ok-bg)',
                    borderRadius: 'var(--radius-sm)',
                    padding: '6px 8px',
                  }}
                >
                  {`1 像素 ≈ ${fmt(transformResult.transform.metersPerPixel, 3)} 米 · 预计底图覆盖 ${fmt(
                    transformResult.transform.worldWidthM,
                    2,
                  )} × ${fmt(transformResult.transform.worldHeightM, 2)} 米`}
                </div>
              ) : (
                <div
                  style={{
                    marginTop: 8,
                    fontSize: 12,
                    color: 'var(--color-bad-text)',
                    background: 'var(--color-bad-bg)',
                    borderRadius: 'var(--radius-sm)',
                    padding: '6px 8px',
                  }}
                >
                  {bothPlaced && transformResult && !transformResult.ok
                    ? transformResult.error
                    : '请先在底图上点选 2 个标定点'}
                </div>
              )
            ) : null}

            {error ? (
              <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
            ) : null}
          </div>

          <div className="modal-foot">
            {background ? (
              <button
                type="button"
                className="btn btn-ghost"
                disabled={isReadOnly || busy}
                onClick={handleRemove}
              >
                移除底图
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setFloorplanOpen(false)}
            >
              取消
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={
                isReadOnly || busy || !sourceUri || !transformResult || !transformResult.ok
              }
              onClick={handleApply}
            >
              应用到底图
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
