/**
 * 平台工具创建/编辑 - 提交载荷组装与回显解析
 */
import _ from 'lodash';

import type { PlatformToolSubmitPayload } from '@model/tool/tool-manage-types';

import { pruneUsageRestrictions, usageRestrictionsToLimits } from '@utils/tool/portrait-account-restriction';

import type { DefaultValueOverrides, FormData, SceneParamOverride, VisibilityScopePayload } from './types';

/** 将表单中的场景/系统参数覆盖配置转为后端 config.default_value_overrides 结构 */
export function buildDefaultValueOverrides(overrides?: Record<string, SceneParamOverride>): DefaultValueOverrides {
  const result: DefaultValueOverrides = {
    scenes: {},
    systems: {},
  };

  if (!overrides) {
    return result;
  }

  Object.values(overrides).forEach((item) => {
    if (!item.override_param_keys?.length) {
      return;
    }

    const paramValues: Record<string, any> = {};
    item.override_param_keys.forEach((key) => {
      const value = item.param_default_values?.[key];
      // 空数组视为未覆盖（不限制数据范围）；正常路径由前端必填校验拦截空默认值
      if (value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) {
        return;
      }
      paramValues[key] = value;
    });

    if (!Object.keys(paramValues).length) {
      return;
    }

    const idKey = String(item.target_id);
    if (item.target_type === 'scene') {
      result.scenes![idKey] = paramValues;
    } else {
      result.systems![idKey] = paramValues;
    }
  });

  return result;
}

/** 将后端 config.default_value_overrides 解析为表单 scene_param_overrides */
export function parseDefaultValueOverrides(
  overrides: DefaultValueOverrides | undefined,
  sceneList: Array<{ id: number; name: string }>,
  systemList: Array<{ id: number | string; name: string }>,
): Record<string, SceneParamOverride> {
  const result: Record<string, SceneParamOverride> = {};

  if (overrides?.scenes) {
    Object.entries(overrides.scenes).forEach(([idStr, paramValues]) => {
      const id = Number(idStr);
      const keys = Object.keys(paramValues || {});
      if (!keys.length) {
        return;
      }
      result[`scene-${id}`] = {
        target_id: id,
        target_type: 'scene',
        target_name: sceneList.find(scene => scene.id === id)?.name || idStr,
        override_param_keys: keys,
        param_default_values: { ...paramValues },
      };
    });
  }

  if (overrides?.systems) {
    Object.entries(overrides.systems).forEach(([idStr, paramValues]) => {
      const keys = Object.keys(paramValues || {});
      if (!keys.length) {
        return;
      }
      result[`system-${idStr}`] = {
        target_id: idStr,
        target_type: 'system',
        target_name: systemList.find(system => String(system.id) === idStr)?.name || idStr,
        override_param_keys: keys,
        param_default_values: { ...paramValues },
      };
    });
  }

  return result;
}

/** 根据当前可见范围计算有效的参数覆盖目标 key（scene-{id} / system-{id}） */
function getValidOverrideTargetKeys(
  visibilityType: FormData['visibility_type'],
  sceneIds: number[],
  systemIds: string[],
): string[] {
  if (visibilityType === 'all_visible'
    || visibilityType === 'all_scenes'
    || visibilityType === 'all_systems') {
    return [];
  }
  if (!sceneIds.length && !systemIds.length) {
    return [];
  }

  const keys: string[] = [];
  if (visibilityType === 'specific_scenes' || visibilityType === 'scenes_and_systems') {
    sceneIds.forEach(id => keys.push(`scene-${id}`));
  }
  if (visibilityType === 'specific_systems' || visibilityType === 'scenes_and_systems') {
    systemIds.forEach(id => keys.push(`system-${id}`));
  }
  return keys;
}

type InputVariableItem = FormData['config']['input_variable'][number];

/** 读取第一步参数的原始默认值（与 scene-param-config 展示逻辑一致） */
export function getInputVariableDefault(param: Pick<InputVariableItem, 'default_value' | 'raw_default_value'>): any {
  if (param.default_value !== undefined && param.default_value !== '') {
    return param.default_value;
  }
  if (param.raw_default_value !== undefined && param.raw_default_value !== '') {
    return param.raw_default_value;
  }
  return param.default_value ?? '';
}

/** 构建第一步参数默认值快照，用于判断第二步覆盖值是否仍为第一步自动代入 */
export function buildInputDefaultSnapshot(inputVariables: InputVariableItem[]): Record<string, any> {
  const snapshot: Record<string, any> = {};
  (inputVariables || []).forEach((param) => {
    if (param.raw_name) {
      snapshot[param.raw_name] = getInputVariableDefault(param);
    }
  });
  return snapshot;
}

const isSameDefaultValue = (left: any, right: any) => _.isEqual(left, right);

type OverrideParamIdentity = InputVariableItem & {
  var_name?: string;
  position?: string;
  split_config?: {
    start_field?: string;
    end_field?: string;
  };
};

/** 与 API 参数表 getData 写入的 raw_name 一致：参数名加传参位置。 */
const generatedParamRawName = (param: OverrideParamIdentity) => {
  const position = param.position || '';
  if (param.field_category === 'time_range_select' || param.field_category === 'time-ranger') {
    return `${param.split_config?.end_field || ''}${param.split_config?.start_field || ''}${position}`;
  }
  if (param.var_name && position) return `${param.var_name}${position}`;
  return param.raw_name || param.var_name || '';
};

/**
 * 覆盖值的参数键可能是详情里的 raw_name、参数名，或参数名加传参位置。
 * 编辑页进入第二步会用 getFields 重写 raw_name，这里对齐到当前参数的 raw_name。
 */
const resolveOverrideParamKey = (key: string, inputVariables: OverrideParamIdentity[]) => {
  const params = inputVariables.filter(param => param.raw_name);
  const exact = params.find(param => param.raw_name === key);
  if (exact?.raw_name) return exact.raw_name;
  const generated = params.find(param => generatedParamRawName(param) === key);
  if (generated?.raw_name) return generated.raw_name;
  const byVarName = params.filter(param => param.var_name && param.var_name === key);
  if (byVarName.length === 1) return byVarName[0].raw_name;
  return '';
};

/**
 * 将 scene_param_overrides 与第一步最新参数、当前可见范围对齐：
 * - 移除已删除的参数覆盖
 * - 移除已取消选中的场景/系统
 * - 更新目标名称
 * - 若覆盖值仍等于进入第二步前的第一步默认值，则同步为最新默认值
 * - API 参数键在 raw_name、参数名、参数名加传参位置之间互相认领
 */
export function reconcileSceneParamOverrides(
  overrides: Record<string, SceneParamOverride> | undefined,
  inputVariables: FormData['config']['input_variable'],
  visibilityType: FormData['visibility_type'],
  sceneIds: number[],
  systemIds: string[],
  sceneList: Array<{ id: number; name: string }>,
  systemList: Array<{ id: number | string; name: string }>,
  previousInputDefaults?: Record<string, any>,
): Record<string, SceneParamOverride> {
  const validTargetKeys = getValidOverrideTargetKeys(visibilityType, sceneIds, systemIds);
  if (!validTargetKeys.length) {
    return {};
  }

  const params = (inputVariables || []) as OverrideParamIdentity[];
  const existing = overrides || {};
  const result: Record<string, SceneParamOverride> = {};
  const currentDefaultMap = buildInputDefaultSnapshot(params);

  validTargetKeys.forEach((key) => {
    const isScene = key.startsWith('scene-');
    const rawId = key.replace(/^(scene|system)-/, '');
    const targetId = isScene ? Number(rawId) : rawId;
    const existingItem = existing[key];
    const overrideKeys: string[] = [];
    const sourceKeyByResolved: Record<string, string> = {};
    (existingItem?.override_param_keys || []).forEach((sourceKey) => {
      const resolvedKey = resolveOverrideParamKey(sourceKey, params);
      if (!resolvedKey || overrideKeys.includes(resolvedKey)) return;
      overrideKeys.push(resolvedKey);
      sourceKeyByResolved[resolvedKey] = sourceKey;
    });
    const paramDefaultValues: Record<string, any> = {};

    overrideKeys.forEach((paramKey) => {
      const sourceKey = sourceKeyByResolved[paramKey];
      const newDefault = currentDefaultMap[paramKey];
      const existingValue = existingItem?.param_default_values?.[sourceKey]
        ?? existingItem?.param_default_values?.[paramKey];
      const previousValue = previousInputDefaults?.[paramKey] ?? previousInputDefaults?.[sourceKey];

      if (existingValue === undefined) {
        paramDefaultValues[paramKey] = newDefault;
        return;
      }

      if (previousInputDefaults
        && isSameDefaultValue(existingValue, previousValue)) {
        paramDefaultValues[paramKey] = newDefault;
        return;
      }

      paramDefaultValues[paramKey] = existingValue;
    });

    const targetName = isScene
      ? sceneList.find(scene => scene.id === targetId)?.name || String(targetId)
      : systemList.find(system => String(system.id) === String(targetId))?.name || String(targetId);

    result[key] = {
      target_id: targetId,
      target_type: isScene ? 'scene' : 'system',
      target_name: targetName,
      override_param_keys: overrideKeys,
      param_default_values: paramDefaultValues,
    };
  });

  return result;
}

/** 是否已选择可见范围（可见范围为必填，未选择时不允许提交） */
export function shouldSubmitVisibilityPayload(formData: Pick<FormData, 'visibility_type' | 'scene_ids' | 'system_ids'>): boolean {
  const visibilityType = formData.visibility_type;
  if (visibilityType === 'all_visible'
    || visibilityType === 'all_scenes'
    || visibilityType === 'all_systems') {
    return true;
  }
  return (formData.scene_ids?.length ?? 0) > 0 || (formData.system_ids?.length ?? 0) > 0;
}

const EMPTY_DEFAULT_VALUE_OVERRIDES: DefaultValueOverrides = { scenes: {}, systems: {} };

/** 组装 visibility 对象（scene_ids / system_ids 数组，符合后端协议） */
export function buildVisibilityPayload(formData: Pick<FormData, 'visibility_type' | 'scene_ids' | 'system_ids'>): VisibilityScopePayload {
  const sceneIds = formData.scene_ids || [];
  const systemIds = (formData.system_ids || []).map(id => String(id));
  const visibilityType = formData.visibility_type;

  if (visibilityType === 'all_visible') {
    return {
      visibility_type: 'all_visible',
      scene_ids: [],
      system_ids: [],
    };
  }

  if (visibilityType === 'all_scenes') {
    return {
      visibility_type: 'all_scenes',
      scene_ids: [],
      system_ids: systemIds,
    };
  }

  if (visibilityType === 'all_systems') {
    return {
      visibility_type: 'all_systems',
      scene_ids: sceneIds,
      system_ids: [],
    };
  }

  if (visibilityType === 'specific_scenes') {
    return {
      visibility_type: 'specific_scenes',
      scene_ids: sceneIds,
      system_ids: [],
    };
  }

  if (visibilityType === 'specific_systems') {
    return {
      visibility_type: 'specific_systems',
      scene_ids: [],
      system_ids: systemIds,
    };
  }

  // scenes_and_systems：某一维 ids 为空表示该维度为「全部」
  return {
    visibility_type: 'scenes_and_systems',
    scene_ids: sceneIds,
    system_ids: systemIds,
  };
}

/** 将列表筛选选中的可见范围项转为查询参数（与 buildVisibilityPayload 规则一致） */
export function buildVisibilitySearchParams(selectedIds: string[]): VisibilityScopePayload | null {
  if (!selectedIds.length) {
    return null;
  }

  if (selectedIds.includes('all_visible')) {
    return buildVisibilityPayload({
      visibility_type: 'all_visible',
      scene_ids: [],
      system_ids: [],
    });
  }

  const sceneIds = selectedIds
    .filter(id => id.startsWith('scene_'))
    .map(id => Number(id.replace('scene_', '')))
    .filter(id => !Number.isNaN(id));
  const systemIds = selectedIds
    .filter(id => id.startsWith('system_'))
    .map(id => String(id.replace('system_', '')));
  const hasAllScenes = selectedIds.includes('all_scenes');
  const hasAllSystems = selectedIds.includes('all_systems');

  let visibilityType: FormData['visibility_type'];
  if (hasAllScenes && hasAllSystems) {
    visibilityType = 'all_visible';
  } else if (hasAllScenes) {
    visibilityType = 'all_scenes';
  } else if (hasAllSystems) {
    visibilityType = 'all_systems';
  } else if (sceneIds.length && !systemIds.length) {
    visibilityType = 'specific_scenes';
  } else if (!sceneIds.length && systemIds.length) {
    visibilityType = 'specific_systems';
  } else if (sceneIds.length && systemIds.length) {
    visibilityType = 'scenes_and_systems';
  } else {
    return null;
  }

  return buildVisibilityPayload({
    visibility_type: visibilityType,
    scene_ids: sceneIds,
    system_ids: systemIds,
  });
}

export function buildVisibilitySearchQuery(selectedIds: string[]): {
  visibility_type?: string;
  scene_ids?: string;
  system_ids?: string;
} {
  const payload = buildVisibilitySearchParams(selectedIds);
  if (!payload) return {};

  const hasSceneIds = payload.scene_ids.length > 0;
  const hasSystemIds = payload.system_ids.length > 0;

  if (hasSceneIds || hasSystemIds) {
    return {
      scene_ids: hasSceneIds ? payload.scene_ids.join(',') : undefined,
      system_ids: hasSystemIds ? payload.system_ids.join(',') : undefined,
    };
  }

  return {
    visibility_type: payload.visibility_type,
  };
}

interface VisibilityLike {
  visibility_type?: string;
  scenes?: Record<string, Record<string, any>>;
  systems?: Record<string, Record<string, any>>;
  scene_ids?: number[];
  system_ids?: Array<number | string>;
}

/** 将 visibility 回填到表单平铺字段（兼容 scenes/systems 对象与 scene_ids/system_ids 数组） */
export function applyVisibilityToFormData(visibility?: VisibilityLike) {
  if (!visibility?.visibility_type) {
    return null;
  }

  const sceneIds = visibility.scenes
    ? Object.keys(visibility.scenes).map(id => Number(id))
    : (visibility.scene_ids || []);
  const systemIds = visibility.systems
    ? Object.keys(visibility.systems)
    : (visibility.system_ids || []).map(id => String(id));

  return {
    scene_ids: sceneIds,
    system_ids: systemIds,
    visibility_type: visibility.visibility_type as FormData['visibility_type'],
  };
}

/** 构建平台工具创建/更新请求体 */
export function buildPlatformToolSubmitPayload(formData: FormData, isEditMode: boolean): PlatformToolSubmitPayload {
  const data = _.cloneDeep(formData) as Record<string, any>;
  const hasVisibilitySelection = shouldSubmitVisibilityPayload(data as FormData);
  const defaultValueOverrides = hasVisibilitySelection
    ? buildDefaultValueOverrides(data.scene_param_overrides)
    : EMPTY_DEFAULT_VALUE_OVERRIDES;

  data.config = {
    ...data.config,
    default_value_overrides: defaultValueOverrides,
  };
  if (data.tool_type === 'smart_page') {
    data.config.usage_limits = usageRestrictionsToLimits(pruneUsageRestrictions(
      data.config.usage_restrictions,
      data.scene_ids || [],
      (data.system_ids || []).map((id: string | number) => String(id)),
      data.visibility_type,
    ));
  }
  delete data.config.usage_restrictions;

  if (hasVisibilitySelection) {
    data.visibility = buildVisibilityPayload(data as FormData);
  }
  data.namespace = data.namespace || data.source || 'default';

  data.status = data.status === 'unpublished' ? 'unpublished' : 'published';
  if (!isEditMode) {
    data.version = data.version || 1;
  }

  delete data.source;
  delete data.users;
  delete data.is_bkvision;
  delete data.updated_at;
  delete data.updated_by;
  delete data.visibility_type;
  delete data.scene_ids;
  delete data.system_ids;
  delete data.scene_param_overrides;
  delete data.scope_id;
  delete data.scene_id;
  delete data.usage_scene;

  return data as PlatformToolSubmitPayload;
}
