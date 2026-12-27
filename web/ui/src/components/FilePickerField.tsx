/**
 * 审计整改收尾补丁：全站纯中文文件选择控件。
 *
 * 口径：
 * - 原生 <input type="file"> 仅作为系统文件框的触发器：视觉隐藏（display: none）、tabIndex=-1、
 *   aria-hidden，不参与任何可见文案，英文浏览器下也不会出现浏览器原生的英文控件文案；
 * - 显式中文按钮「选择文件」是唯一入口，点击后由程序触发 input.click()；
 * - 已选文件名（或中文占位「未选择文件」）渲染为独立非点击 <span>，点击它绝不弹出系统文件框；
 * - 字段标题使用普通 <span>（不使用 <label htmlFor>），避免点击标题文字意外触发文件框；
 * - 保留 id / data-testid / inputRef 透传，便于测试定位文件输入与执行清空动作。
 */

import { useRef, type ChangeEvent } from 'react';

export type FilePickerFieldProps = {
  /** 字段标题（渲染为普通 <span>，不使用 <label htmlFor>） */
  label?: string;
  /** 原生文件输入 id，保持既有测试定位不变 */
  id?: string;
  /** 原生文件输入 data-testid */
  dataTestId?: string;
  accept?: string;
  disabled?: boolean;
  /** 中文按钮文案，默认「选择文件」 */
  buttonLabel?: string;
  /** 按钮样式，默认 'btn btn-sm' */
  buttonClassName?: string;
  /** 已选文件名；为空时显示中文占位 */
  fileName?: string | null;
  /** 未选文件时的中文占位，默认「未选择文件」 */
  placeholder?: string;
  /** 透传父组件持有的 input ref（用于清空 value 等动作） */
  inputRef?: { current: HTMLInputElement | null };
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void;
  /** 外层容器附加类名 */
  className?: string;
};

export function FilePickerField({
  label,
  id,
  dataTestId,
  accept,
  disabled = false,
  buttonLabel = '选择文件',
  buttonClassName = 'btn btn-sm',
  fileName,
  placeholder = '未选择文件',
  inputRef,
  onChange,
  className,
}: FilePickerFieldProps) {
  const innerRef = useRef<HTMLInputElement | null>(null);
  const ref = inputRef ?? innerRef;

  return (
    <div className={className ? `file-picker ${className}` : 'file-picker'}>
      {label ? <span className="field-label">{label}</span> : null}
      <div className="file-picker-row">
        <button
          type="button"
          className={buttonClassName}
          disabled={disabled}
          onClick={() => ref.current?.click()}
        >
          {buttonLabel}
        </button>
        <span className="file-picker-name">{fileName || placeholder}</span>
      </div>
      <input
        ref={ref}
        id={id}
        data-testid={dataTestId}
        type="file"
        accept={accept}
        disabled={disabled}
        tabIndex={-1}
        aria-hidden="true"
        style={{ display: 'none' }}
        onChange={onChange}
      />
    </div>
  );
}
