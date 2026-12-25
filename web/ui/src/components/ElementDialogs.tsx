import * as Dialog from '@radix-ui/react-dialog';
import { useEffect, useState, type FormEvent } from 'react';

import { useWorkbench } from '../store/useWorkbench';

const SPACE_CLASS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'workstation', label: '加工工位' },
  { value: 'storage', label: '货架存储' },
  { value: 'dock', label: '收发月台' },
  { value: 'buffer', label: '缓冲暂存' },
  { value: 'inspection', label: '检验测试' },
  { value: 'utility', label: '功能区域' },
];

const FLOW_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'from_to_trip', label: '起止频次（按周期车次）' },
  { value: 'process_routing', label: '工艺路线（按产量与流量系数）' },
  { value: 'subjective_opinion', label: '主观关系（按密切度等级）' },
];

const CLOSENESS_OPTIONS = ['A', 'E', 'I', 'O', 'U', 'X'];

function StationForm() {
  const dialog = useWorkbench((s) => s.elementDialog);
  const openElementDialog = useWorkbench((s) => s.openElementDialog);
  const addStation = useWorkbench((s) => s.addStation);

  const [displayName, setDisplayName] = useState('');
  const [spaceClass, setSpaceClass] = useState('workstation');
  const [posX, setPosX] = useState(0);
  const [posY, setPosY] = useState(0);
  const [rotationDeg, setRotationDeg] = useState(0);
  const [isLocked, setIsLocked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!dialog) return;
    setDisplayName('');
    setSpaceClass('workstation');
    setPosX(Math.round(dialog.point.x * 2) / 2);
    setPosY(Math.round(dialog.point.y * 2) / 2);
    setRotationDeg(0);
    setIsLocked(false);
    setError(null);
    setBusy(false);
  }, [dialog]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!displayName.trim()) {
      setError('请填写工位名称。');
      return;
    }
    if (!Number.isFinite(posX) || !Number.isFinite(posY)) {
      setError('坐标必须是数字。');
      return;
    }
    setBusy(true);
    setError(null);
    await addStation({
      displayName: displayName.trim(),
      spaceClass: spaceClass as 'workstation',
      posX,
      posY,
      rotationDeg,
      isLocked,
    });
    setBusy(false);
  };

  return (
    <form onSubmit={(event) => void submit(event)}>
      <div className="modal-head">
        <Dialog.Title asChild>
          <h3>新建草稿工位</h3>
        </Dialog.Title>
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          onClick={() => openElementDialog(null)}
        >
          关闭
        </button>
      </div>
      <div className="modal-body">
        <p className="panel-lead">
          新工位将写入草稿工作区，权威状态强制为「候选未批准」、时间组为「推演建议」，并立即重算评估。
        </p>
        <div className="field" style={{ marginBottom: 10 }}>
          <label htmlFor="station-name">工位名称</label>
          <input
            id="station-name"
            type="text"
            value={displayName}
            placeholder="例如：临时缓存区"
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </div>
        <div className="field" style={{ marginBottom: 10 }}>
          <label htmlFor="station-space-class">空间类别</label>
          <select
            id="station-space-class"
            className="tb-select"
            style={{ width: '100%', height: 29 }}
            value={spaceClass}
            onChange={(event) => setSpaceClass(event.target.value)}
          >
            {SPACE_CLASS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div className="form-row">
          <div className="field">
            <label htmlFor="station-pos-x">X 坐标（m）</label>
            <input
              id="station-pos-x"
              type="number"
              step={0.5}
              className="num"
              value={posX}
              onChange={(event) => setPosX(Number.parseFloat(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="station-pos-y">Y 坐标（m）</label>
            <input
              id="station-pos-y"
              type="number"
              step={0.5}
              className="num"
              value={posY}
              onChange={(event) => setPosY(Number.parseFloat(event.target.value))}
            />
          </div>
        </div>
        <div className="form-row">
          <div className="field">
            <label htmlFor="station-rotation">朝向</label>
            <select
              id="station-rotation"
              className="tb-select"
              style={{ width: '100%', height: 29 }}
              value={rotationDeg}
              onChange={(event) => setRotationDeg(Number.parseInt(event.target.value, 10))}
            >
              <option value={0}>0°</option>
              <option value={90}>90°</option>
              <option value={180}>180°</option>
              <option value={270}>270°</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="station-locked">位置锁定</label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, height: 29 }}>
              <input
                id="station-locked"
                type="checkbox"
                checked={isLocked}
                onChange={(event) => setIsLocked(event.target.checked)}
              />
              <span style={{ fontSize: 12.5 }}>创建后锁定，不可拖动</span>
            </label>
          </div>
        </div>
        {error ? (
          <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
        ) : null}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={() => openElementDialog(null)}>
          取消
        </button>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? '提交中…' : '新建并重算'}
        </button>
      </div>
    </form>
  );
}

function FlowForm() {
  const dialog = useWorkbench((s) => s.elementDialog);
  const caseDetail = useWorkbench((s) => s.caseDetail);
  const openElementDialog = useWorkbench((s) => s.openElementDialog);
  const addFlow = useWorkbench((s) => s.addFlow);

  const roles = caseDetail?.anchors.manufacturingRoles ?? [];
  const equipments = caseDetail?.anchors.handlingEquipmentProfiles ?? [];
  const materials = caseDetail?.anchors.materialDefinitions ?? [];
  const evaluators = caseDetail?.anchors.evaluatorProfiles ?? [];

  const [displayName, setDisplayName] = useState('');
  const [flowType, setFlowType] = useState('from_to_trip');
  const [fromRoleId, setFromRoleId] = useState('');
  const [toRoleId, setToRoleId] = useState('');
  const [equipmentProfileId, setEquipmentProfileId] = useState('');
  const [materialId, setMaterialId] = useState('');
  const [evaluatorId, setEvaluatorId] = useState('');
  const [tripCount, setTripCount] = useState(10);
  const [flowFactor, setFlowFactor] = useState(1);
  const [unitLoad, setUnitLoad] = useState(0);
  const [closenessGrade, setClosenessGrade] = useState('A');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!dialog) return;
    setDisplayName('');
    setFlowType('from_to_trip');
    setFromRoleId(dialog.presetRoleId ?? roles[0]?.id ?? '');
    setToRoleId(roles[1]?.id ?? roles[0]?.id ?? '');
    setEquipmentProfileId(equipments[0]?.id ?? '');
    setMaterialId(materials[0]?.id ?? '');
    setEvaluatorId(evaluators[0]?.id ?? '');
    setTripCount(10);
    setFlowFactor(1);
    setUnitLoad(0);
    setClosenessGrade('A');
    setError(null);
    setBusy(false);
  }, [dialog]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!displayName.trim()) {
      setError('请填写流线名称。');
      return;
    }
    if (!fromRoleId || !toRoleId) {
      setError('请选择起点与终点工位。');
      return;
    }
    if (fromRoleId === toRoleId) {
      setError('起点与终点工位不能相同。');
      return;
    }
    if (flowType !== 'subjective_opinion' && !equipmentProfileId) {
      setError('请选择搬运设备。');
      return;
    }
    if (flowType === 'from_to_trip' && !(tripCount > 0)) {
      setError('周期车次必须大于 0。');
      return;
    }
    if (flowType === 'process_routing' && (!materialId || !(flowFactor > 0))) {
      setError('工艺路线流必须选择物料并填写大于 0 的流量系数。');
      return;
    }
    setBusy(true);
    setError(null);
    await addFlow({
      displayName: displayName.trim(),
      flowType: flowType as 'from_to_trip',
      fromRoleId,
      toRoleId,
      equipmentProfileId: flowType === 'subjective_opinion' ? undefined : equipmentProfileId || undefined,
      materialId: flowType === 'process_routing' ? materialId || undefined : undefined,
      evaluatorId: flowType === 'subjective_opinion' ? evaluatorId || undefined : undefined,
      tripCountPerPeriod: flowType === 'from_to_trip' ? tripCount : undefined,
      flowFactor: flowType === 'process_routing' ? flowFactor : undefined,
      unitLoad: unitLoad > 0 ? unitLoad : undefined,
      closenessGrade:
        flowType === 'subjective_opinion' ? (closenessGrade as 'A') : undefined,
    });
    setBusy(false);
  };

  return (
    <form onSubmit={(event) => void submit(event)}>
      <div className="modal-head">
        <Dialog.Title asChild>
          <h3>新建草稿流线</h3>
        </Dialog.Title>
        <button
          type="button"
          className="btn btn-sm btn-ghost"
          onClick={() => openElementDialog(null)}
        >
          关闭
        </button>
      </div>
      <div className="modal-body">
        <p className="panel-lead">
          新流线将写入草稿主锚点（候选未批准 · 推演建议），写前通过锚点校验并立即重算评估。
        </p>
        <div className="field" style={{ marginBottom: 10 }}>
          <label htmlFor="flow-name">流线名称</label>
          <input
            id="flow-name"
            type="text"
            value={displayName}
            placeholder="例如：缓存区 → 检验"
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </div>
        <div className="field" style={{ marginBottom: 10 }}>
          <label htmlFor="flow-type">流线类型</label>
          <select
            id="flow-type"
            className="tb-select"
            style={{ width: '100%', height: 29 }}
            value={flowType}
            onChange={(event) => setFlowType(event.target.value)}
          >
            {FLOW_TYPE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <div className="form-row">
          <div className="field">
            <label htmlFor="flow-from">起点工位</label>
            <select
              id="flow-from"
              className="tb-select"
              style={{ width: '100%', height: 29 }}
              value={fromRoleId}
              onChange={(event) => setFromRoleId(event.target.value)}
            >
              {roles.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.displayName}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="flow-to">终点工位</label>
            <select
              id="flow-to"
              className="tb-select"
              style={{ width: '100%', height: 29 }}
              value={toRoleId}
              onChange={(event) => setToRoleId(event.target.value)}
            >
              {roles.map((role) => (
                <option key={role.id} value={role.id}>
                  {role.displayName}
                </option>
              ))}
            </select>
          </div>
        </div>

        {flowType === 'subjective_opinion' ? (
          <div className="form-row">
            <div className="field">
              <label htmlFor="flow-grade">密切度等级</label>
              <select
                id="flow-grade"
                className="tb-select"
                style={{ width: '100%', height: 29 }}
                value={closenessGrade}
                onChange={(event) => setClosenessGrade(event.target.value)}
              >
                {CLOSENESS_OPTIONS.map((grade) => (
                  <option key={grade} value={grade}>
                    {grade}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="flow-evaluator">评价人</label>
              <select
                id="flow-evaluator"
                className="tb-select"
                style={{ width: '100%', height: 29 }}
                value={evaluatorId}
                onChange={(event) => setEvaluatorId(event.target.value)}
              >
                <option value="">（不指定）</option>
                {evaluators.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.displayName}
                  </option>
                ))}
              </select>
            </div>
          </div>
        ) : (
          <>
            <div className="field" style={{ marginBottom: 10 }}>
              <label htmlFor="flow-equipment">搬运设备</label>
              <select
                id="flow-equipment"
                className="tb-select"
                style={{ width: '100%', height: 29 }}
                value={equipmentProfileId}
                onChange={(event) => setEquipmentProfileId(event.target.value)}
              >
                {equipments.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.displayName}
                  </option>
                ))}
              </select>
            </div>
            {flowType === 'from_to_trip' ? (
              <div className="field" style={{ marginBottom: 10 }}>
                <label htmlFor="flow-trips">周期车次（次/日）</label>
                <input
                  id="flow-trips"
                  type="number"
                  step={1}
                  min={0}
                  className="num"
                  value={tripCount}
                  onChange={(event) => setTripCount(Number.parseFloat(event.target.value))}
                />
              </div>
            ) : (
              <div className="form-row">
                <div className="field">
                  <label htmlFor="flow-material">物料</label>
                  <select
                    id="flow-material"
                    className="tb-select"
                    style={{ width: '100%', height: 29 }}
                    value={materialId}
                    onChange={(event) => setMaterialId(event.target.value)}
                  >
                    {materials.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.displayName}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="flow-factor">流量系数</label>
                  <input
                    id="flow-factor"
                    type="number"
                    step={0.1}
                    min={0}
                    className="num"
                    value={flowFactor}
                    onChange={(event) => setFlowFactor(Number.parseFloat(event.target.value))}
                  />
                </div>
              </div>
            )}
            <div className="field">
              <label htmlFor="flow-unit-load">单位载量（留空则用设备默认值）</label>
              <input
                id="flow-unit-load"
                type="number"
                step={1}
                min={0}
                className="num"
                value={unitLoad}
                onChange={(event) => setUnitLoad(Number.parseFloat(event.target.value))}
              />
            </div>
          </>
        )}

        {error ? (
          <div style={{ marginTop: 8, color: 'var(--color-bad)', fontSize: 12 }}>{error}</div>
        ) : null}
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={() => openElementDialog(null)}>
          取消
        </button>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? '提交中…' : '新建并重算'}
        </button>
      </div>
    </form>
  );
}

export function ElementDialogs() {
  const dialog = useWorkbench((s) => s.elementDialog);
  const openElementDialog = useWorkbench((s) => s.openElementDialog);

  return (
    <Dialog.Root
      open={dialog !== null}
      onOpenChange={(open) => {
        if (!open) openElementDialog(null);
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="modal-backdrop" />
        <Dialog.Content className="modal-card" aria-describedby={undefined}>
          {dialog?.kind === 'station' ? <StationForm /> : null}
          {dialog?.kind === 'flow' ? <FlowForm /> : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
