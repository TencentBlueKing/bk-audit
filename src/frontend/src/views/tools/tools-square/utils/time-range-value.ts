import { DateRange } from '@blueking/date-picker';

/**
 * 将时间范围选择器（time_range_select）的值统一转换为绝对时间字符串。
 * 配置默认值 / URL / sessionStorage 缓存中可能存的是相对时间表达式（如 now-7d），
 * 而后端 execute 只接受绝对时间或时间戳，因此在组装 tool_variables 时必须转换，
 * 不能依赖表单组件是否渲染（隐藏参数、自动执行等场景表单可能未挂载）。
 * 注意：bk_vision 的 time-ranger 类型不走此转换，相对时间直接透传给 BKVision SDK。
 */
export const formatTimeRangeSelectValue = (value: unknown): unknown => {
  if (
    !Array.isArray(value)
    || value.length !== 2
    || value.some(v => v === null || v === undefined || v === '')
  ) {
    return value;
  }
  try {
    const date = new DateRange(value, 'YYYY-MM-DD HH:mm:ss', window.timezone);
    if (date.startDisplayText && date.endDisplayText) {
      return [date.startDisplayText, date.endDisplayText];
    }
  } catch {
    // 转换失败时保留原值，由后端校验兜底
  }
  return value;
};

/** 选择器展示用：相对时间展开成绝对起止，避免控件只显示「今天」这类快捷名。 */
export const toTimeRangePickerDisplayValue = (value: unknown): unknown => {
  if (!Array.isArray(value) || value.length === 0) return [];
  return formatTimeRangeSelectValue(value);
};

const trimText = (value: unknown) => String(value ?? '').trim();

export const isTimeRangeCategory = (category?: string) => (
  category === 'time_range_select' || category === 'time-ranger'
);

/**
 * 时间范围字段 label：显示名(开始参数名-结束参数名)。
 * 没有显示名时只展示开始参数名-结束参数名。
 */
export const formatTimeRangeFieldLabel = (item?: Record<string, any> | null): string => {
  const split = item?.split_config || {};
  const start = trimText(split.start_field);
  const end = trimText(split.end_field);
  const names = start && end ? `${start}-${end}` : (start || end);
  const displayName = trimText(item?.display_name);
  if (displayName && names) return `${displayName}(${names})`;
  return displayName || names;
};

/** 工具时间范围控件上的起止文案：开始时间 - 结束时间。 */
export const formatTimeRangeLabel = (value: unknown): string => {
  const range = formatTimeRangeSelectValue(value);
  if (
    !Array.isArray(range)
    || range.length !== 2
    || !range[0]
    || !range[1]
  ) {
    return '';
  }
  return `${range[0]} - ${range[1]}`;
};

/** API 工具和时间范围依赖提交两个毫秒整数。相对表达式按当前时区展开。 */
export const toEpochRange = (value: unknown): [number, number] | null => {
  if (!Array.isArray(value) || value.length !== 2) return null;
  if (value.some(item => item === null || item === undefined || item === '')) return null;
  if (value.every(item => typeof item === 'number' && Number.isFinite(item))) {
    return [Math.trunc(value[0]), Math.trunc(value[1])];
  }
  try {
    const date = new DateRange(value as [string, string], 'YYYY-MM-DD HH:mm:ss', window.timezone);
    const start = date.startDate?.valueOf();
    const end = date.endDate?.valueOf();
    if (typeof start === 'number' && typeof end === 'number' && Number.isFinite(start) && Number.isFinite(end)) {
      return [Math.trunc(start), Math.trunc(end)];
    }
  } catch {
    return null;
  }
  return null;
};
