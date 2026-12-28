import { cloneDeep } from 'lodash';

import type { ToolDetailScopeQuery } from '@/utils/assist/scene-system-params';

export const isEmptySearchValue = (value: unknown): boolean => {
  if (value === undefined || value === null || value === '') {
    return true;
  }
  if (Array.isArray(value)) {
    return value.length === 0 || value.every(item => item === '' || item === null || item === undefined);
  }
  return false;
};

/**
 * 从工具详情 input_variable 项读取查询输入默认值。
 * 后端已按 scene_id/system_id 合并 default_value_overrides，应使用 default_value 字段。
 */
export const getSearchItemDefaultValue = (item: {
  default_value?: unknown;
  field_category?: string;
}): unknown => {
  const { default_value: defaultValue, field_category: fieldCategory } = item;
  if (!isEmptySearchValue(defaultValue)) {
    // 多选、时间区间等控件可能原地修改数组，不能污染再次重置的依据。
    return cloneDeep(defaultValue);
  }
  if (fieldCategory === 'single_person_select') {
    return '';
  }
  if (fieldCategory === 'person_select' || fieldCategory === 'time_range_select'
    || fieldCategory === 'time-ranger' || fieldCategory === 'multiselect') {
    return [];
  }
  return defaultValue === '' ? '' : null;
};

// 人员/业务联动会清空下游行的临时 default_value，重置时必须从工具详情取回配置值。
export const restoreSearchDefaults = <T extends { raw_name: string; field_category: string; default_value?: unknown }>(
  items: T[],
  configured: Array<{ raw_name: string; default_value?: unknown }> = [],
) => {
  const defaults = new Map(configured.map(item => [item.raw_name, item.default_value]));
  return items.map((item) => {
    const field = defaults.has(item.raw_name) ? { ...item, default_value: defaults.get(item.raw_name) } : item;
    return { ...field, value: getSearchItemDefaultValue(field) };
  });
};

/** 下钻映射值为空时回退到工具详情默认值，避免 execute 传 null */
export const resolveSearchValueWithDefault = (
  resolved: unknown,
  item: {
    default_value?: unknown;
    field_category?: string;
  },
): unknown => {
  if (!isEmptySearchValue(resolved)) {
    return resolved;
  }
  return getSearchItemDefaultValue(item);
};

/** 按可见范围隔离 sessionStorage 中的用户输入缓存 */
export const buildSearchValuesCacheKey = (
  uid: string,
  scopeQuery: ToolDetailScopeQuery = {},
): string => {
  const { scene_id: sceneId, system_id: systemId } = scopeQuery;
  if (sceneId !== undefined) {
    return `${uid}:scene:${sceneId}`;
  }
  if (systemId) {
    return `${uid}:system:${systemId}`;
  }
  return uid;
};

export const clearSearchValuesCacheByUid = (
  cacheMap: Record<string, Record<string, unknown>>,
  uid: string,
): Record<string, Record<string, unknown>> => {
  const keysToRemove = Object.keys(cacheMap)
    .filter(key => key === uid || key.startsWith(`${uid}:`));
  if (!keysToRemove.length) {
    return cacheMap;
  }
  const next = { ...cacheMap };
  keysToRemove.forEach((key) => {
    delete next[key];
  });
  return next;
};
