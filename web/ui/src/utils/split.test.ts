/**
 * 左右分栏宽度调节纯函数单测（前端体验补丁：流线与热力分析同屏联动）。
 */

import { describe, expect, it } from 'vitest';

import {
  SPLIT_DEFAULT_PCT,
  SPLIT_KEY_STEP_PCT,
  SPLIT_MAX_PCT,
  SPLIT_MIN_PCT,
  SPLIT_STORAGE_KEY,
  clampSplitPercent,
  readSplitPercent,
  splitPercentFromClientX,
  splitPercentFromKey,
  writeSplitPercent,
  type SplitStorage,
} from './split';

/** 内存版存储桩，记录写入内容 */
function memoryStorage(initial: Record<string, string> = {}): SplitStorage & {
  data: Record<string, string>;
} {
  const data: Record<string, string> = { ...initial };
  return {
    data,
    getItem: (key: string) => (key in data ? data[key] : null),
    setItem: (key: string, value: string) => {
      data[key] = value;
    },
  };
}

describe('clampSplitPercent', () => {
  it('区间内原样保留并保留一位小数', () => {
    expect(clampSplitPercent(48)).toBe(48);
    expect(clampSplitPercent(33.333)).toBe(33.3);
  });

  it('越界夹到上下限', () => {
    expect(clampSplitPercent(5)).toBe(SPLIT_MIN_PCT);
    expect(clampSplitPercent(95)).toBe(SPLIT_MAX_PCT);
  });

  it('非法输入回落默认值', () => {
    expect(clampSplitPercent(Number.NaN)).toBe(SPLIT_DEFAULT_PCT);
    expect(clampSplitPercent(Number.POSITIVE_INFINITY)).toBe(SPLIT_DEFAULT_PCT);
  });
});

describe('splitPercentFromClientX', () => {
  it('按容器宽度换算百分比', () => {
    expect(splitPercentFromClientX(0, 1000, 480)).toBe(48);
    expect(splitPercentFromClientX(100, 1000, 600)).toBe(50);
  });

  it('拖出容器两侧时夹到上下限', () => {
    expect(splitPercentFromClientX(0, 1000, -200)).toBe(SPLIT_MIN_PCT);
    expect(splitPercentFromClientX(0, 1000, 5000)).toBe(SPLIT_MAX_PCT);
  });

  it('容器宽度不可用时回落默认值', () => {
    expect(splitPercentFromClientX(0, 0, 480)).toBe(SPLIT_DEFAULT_PCT);
    expect(splitPercentFromClientX(0, Number.NaN, 480)).toBe(SPLIT_DEFAULT_PCT);
  });
});

describe('splitPercentFromKey', () => {
  it('方向键按步长移动并夹取', () => {
    expect(splitPercentFromKey(48, 'ArrowLeft')).toBe(48 - SPLIT_KEY_STEP_PCT);
    expect(splitPercentFromKey(48, 'ArrowRight')).toBe(48 + SPLIT_KEY_STEP_PCT);
    expect(splitPercentFromKey(SPLIT_MIN_PCT, 'ArrowLeft')).toBe(SPLIT_MIN_PCT);
    expect(splitPercentFromKey(SPLIT_MAX_PCT, 'ArrowRight')).toBe(SPLIT_MAX_PCT);
  });

  it('Home / End 直达上下限', () => {
    expect(splitPercentFromKey(48, 'Home')).toBe(SPLIT_MIN_PCT);
    expect(splitPercentFromKey(48, 'End')).toBe(SPLIT_MAX_PCT);
  });

  it('其余按键不处理', () => {
    expect(splitPercentFromKey(48, 'Enter')).toBeNull();
    expect(splitPercentFromKey(48, 'a')).toBeNull();
  });
});

describe('分栏宽度持久化', () => {
  it('写入后能原样读回', () => {
    const storage = memoryStorage();
    writeSplitPercent(storage, 34.04);
    expect(storage.data[SPLIT_STORAGE_KEY]).toBe('34');
    expect(readSplitPercent(storage)).toBe(34);
  });

  it('无记录 / 空串 / 非法值回落默认值', () => {
    expect(readSplitPercent(memoryStorage())).toBe(SPLIT_DEFAULT_PCT);
    expect(readSplitPercent(memoryStorage({ [SPLIT_STORAGE_KEY]: '   ' }))).toBe(
      SPLIT_DEFAULT_PCT,
    );
    expect(readSplitPercent(memoryStorage({ [SPLIT_STORAGE_KEY]: 'abc' }))).toBe(
      SPLIT_DEFAULT_PCT,
    );
  });

  it('被篡改的越界值夹回可调区间', () => {
    expect(readSplitPercent(memoryStorage({ [SPLIT_STORAGE_KEY]: '5' }))).toBe(SPLIT_MIN_PCT);
    expect(readSplitPercent(memoryStorage({ [SPLIT_STORAGE_KEY]: '99' }))).toBe(SPLIT_MAX_PCT);
  });

  it('存储不可用时读写都不抛错', () => {
    expect(readSplitPercent(null)).toBe(SPLIT_DEFAULT_PCT);
    expect(() => writeSplitPercent(null, 40)).not.toThrow();
    const broken: SplitStorage = {
      getItem: () => {
        throw new Error('denied');
      },
      setItem: () => {
        throw new Error('quota');
      },
    };
    expect(readSplitPercent(broken)).toBe(SPLIT_DEFAULT_PCT);
    expect(() => writeSplitPercent(broken, 40)).not.toThrow();
  });

  it('写入前先夹取，非法值不落脏数据', () => {
    const storage = memoryStorage();
    writeSplitPercent(storage, 500);
    expect(storage.data[SPLIT_STORAGE_KEY]).toBe(String(SPLIT_MAX_PCT));
    writeSplitPercent(storage, Number.NaN);
    expect(storage.data[SPLIT_STORAGE_KEY]).toBe(String(SPLIT_DEFAULT_PCT));
  });
});
