/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
    software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
*/

type SceneSystemParams = {
  scope_id: string;
  scope_type: string;
};

export const SCENE_SELECTOR_STORAGE_KEY = 'scene-system-selector:selected';
const SCENE_SELECTOR_LAST_SWITCH_KEY = 'scene-system-selector:lastSwitchAt';

/** 内存中的当前选中场景（同步写入，避免连续切换时 API 仍读上一次 URL/localStorage） */
let activeSceneSelection: SceneSystemParams | null = null;

const selectionToSceneParams = (item: {
  id: string;
  type: 'aggregate' | 'scene' | 'system';
}): SceneSystemParams => {
  if (item.id === 'allSecen') {
    return { scope_id: '', scope_type: 'cross_scene' };
  }
  if (item.id === 'allSystem') {
    return { scope_id: '', scope_type: 'cross_system' };
  }
  return {
    scope_id: item.id,
    scope_type: item.type === 'system' ? 'system' : 'scene',
  };
};

/** 用户切换场景时立即写入，供 getSceneSystemParams 优先读取 */
export const setActiveSceneSelection = (item: {
  id: string;
  type: 'aggregate' | 'scene' | 'system';
} | null) => {
  activeSceneSelection = item?.id ? selectionToSceneParams(item) : null;
};

export const clearActiveSceneSelection = () => {
  activeSceneSelection = null;
};

/** 标记用户刚手动切换场景（10s 内优先 localStorage，避免 stale URL 覆盖） */
export const markSceneSelectorSwitched = () => {
  sessionStorage.setItem(SCENE_SELECTOR_LAST_SWITCH_KEY, String(Date.now()));
};

/** 清除手动切换标记（权限被回收等系统跳转时避免把 URL 打回旧场景） */
export const clearRecentSceneSwitch = () => {
  sessionStorage.removeItem(SCENE_SELECTOR_LAST_SWITCH_KEY);
};

const isRecentSceneSwitch = () => {
  const lastSwitch = Number(sessionStorage.getItem(SCENE_SELECTOR_LAST_SWITCH_KEY) || 0);
  return Date.now() - lastSwitch < 10000;
};

/** 用户刚手动切换场景（10s 内优先选中项，避免 stale URL 覆盖） */
export const isRecentManualSceneSwitch = isRecentSceneSwitch;

/** 场景选择器占位 ID，不能作为列表查询的 scene_id */
export const isSceneSelectorSentinelId = (id: unknown) => (
  id === 'allSecen' || id === 'allSystem'
);

const getSelectionSceneKey = (params: SceneSystemParams) => {
  if (params.scope_type === 'cross_scene') return 'allSecen';
  if (params.scope_type === 'cross_system') return 'allSystem';
  return params.scope_id;
};

export const buildSceneContextQueryFromSelection = (item: {
  id: string;
  type: 'aggregate' | 'scene' | 'system';
} | null): Record<string, string> => {
  if (!item?.id) return {};
  if (item.type === 'scene') {
    return { scene_id: item.id, scope_id: item.id, scope_type: 'scene' };
  }
  if (item.type === 'system') {
    return { scene_id: item.id, scope_id: item.id, scope_type: 'system' };
  }
  if (item.id === 'allSecen') {
    return { scene_id: 'allSecen', scope_id: '', scope_type: 'cross_scene' };
  }
  if (item.id === 'allSystem') {
    return { scene_id: 'allSystem', scope_id: '', scope_type: 'cross_system' };
  }
  return { scene_id: item.id, scope_id: item.id, scope_type: 'scene' };
};

const firstQueryValue = (value: unknown) => {
  if (Array.isArray(value)) return String(value[0] ?? '');
  if (value === undefined || value === null) return '';
  return String(value);
};

/** 地址栏当前是系统范围。此时 scene_id 是系统 id，不能当作场景 id。 */
export const isSystemScopedContextQuery = (query: {
  scene_id?: unknown;
  scope_id?: unknown;
  scope_type?: unknown;
} = {}) => {
  const scopeType = firstQueryValue(query.scope_type);
  const rawId = firstQueryValue(query.scene_id) || firstQueryValue(query.scope_id);
  return scopeType === 'system' || scopeType === 'cross_system' || rawId === 'allSystem';
};

/** 根据当前生效的场景上下文生成 URL query */
export const getSceneContextQuery = (): Record<string, string> => {
  const { scope_id: scopeId, scope_type: scopeType } = getSceneSystemParams();
  if (scopeType === 'cross_scene') {
    return { scene_id: 'allSecen', scope_id: '', scope_type: 'cross_scene' };
  }
  if (scopeType === 'cross_system') {
    return { scene_id: 'allSystem', scope_id: '', scope_type: 'cross_system' };
  }
  if (scopeId) {
    return {
      scene_id: scopeId,
      scope_id: scopeId,
      scope_type: scopeType || 'scene',
    };
  }
  return {};
};

/** 同步场景上下文到地址栏（列表页 replaceSearchParams 依赖这里的实时 URL） */
export const syncSceneContextToUrl = (queryOverride?: Record<string, string>) => {
  const query = queryOverride || getSceneContextQuery();
  if (!Object.keys(query).length) return;
  const params = new URLSearchParams(window.location.search);
  ['scene_id', 'scope_id', 'scope_type'].forEach((key) => {
    if (!(key in query)) return;
    const value = query[key];
    if (value === '') {
      params.delete(key);
    } else {
      params.set(key, value);
    }
  });
  const search = params.toString();
  const hash = window.location.hash || '';
  const nextUrl = `${window.location.pathname}${search ? `?${search}` : ''}${hash}`;
  const currentUrl = `${window.location.pathname}${window.location.search}${hash}`;
  // 地址没变就不要 replace / popstate。复制标签时列表会再同步一次相同场景参数，
  // 无方向的 popstate 会被 Vue Router 当成失败后退，退回进入页面前的历史。
  if (nextUrl === currentUrl) return;
  window.history.replaceState(window.history.state, '', nextUrl);
  window.dispatchEvent(new PopStateEvent('popstate'));
};

/** 读取地址栏当前 query（不依赖可能滞后的 vue-router route.query） */
export const getQueryFromLocation = (): Record<string, string> => {
  const params = new URLSearchParams(window.location.search);
  const query: Record<string, string> = {};
  Array.from(new Set(params.keys())).forEach((key) => {
    const values = params.getAll(key);
    query[key] = values.length <= 1 ? (values[0] ?? '') : values.join(',');
  });
  return query;
};

/**
 * 从 URL query 解析场景/系统参数
 * 优先级：scene_id > scope_id + scope_type
 */
const getParamsFromUrl = (): SceneSystemParams | null => {
  try {
    const urlParams = new URLSearchParams(window.location.search);
    const urlSceneId = urlParams.get('scene_id');
    const urlScopeId = urlParams.get('scope_id');
    const urlScopeType = urlParams.get('scope_type') || '';

    // scene_id 优先级最高（深链 / 产生风险单等入口的临时切换）
    if (urlSceneId) {
      if (urlSceneId === 'allSecen') {
        return { scope_id: '', scope_type: 'cross_scene' };
      }
      if (urlSceneId === 'allSystem') {
        return { scope_id: '', scope_type: 'cross_system' };
      }
      return {
        scope_id: urlSceneId,
        scope_type: urlScopeType || 'scene',
      };
    }

    if (urlScopeId && urlScopeType === 'scene') {
      return {
        scope_id: urlScopeId,
        scope_type: 'scene',
      };
    }
    if (urlScopeId && urlScopeType === 'system') {
      return {
        scope_id: urlScopeId,
        scope_type: 'system',
      };
    }
    if (!urlScopeId && urlScopeType === 'cross_scene') {
      return {
        scope_id: '',
        scope_type: 'cross_scene',
      };
    }
    if (!urlScopeId && urlScopeType === 'cross_system') {
      return {
        scope_id: '',
        scope_type: 'cross_system',
      };
    }
  } catch {
    // URL 解析失败，忽略
  }
  return null;
};

/**
 * 从 localStorage 解析场景/系统参数
 */
const getParamsFromStorage = (): SceneSystemParams | null => {
  try {
    const scopeInfo = JSON.parse(localStorage.getItem(SCENE_SELECTOR_STORAGE_KEY) || '{}');
    if (!scopeInfo?.id) {
      return null;
    }
    if (scopeInfo.id === 'allSecen') {
      return {
        scope_id: '',
        scope_type: 'cross_scene',
      };
    }
    if (scopeInfo.id === 'allSystem') {
      return {
        scope_id: '',
        scope_type: 'cross_system',
      };
    }
    return {
      scope_id: scopeInfo.id,
      scope_type: scopeInfo.type === 'scene' ? 'scene' : 'system',
    };
  } catch {
    return null;
  }
};

/**
 * @desc 获取场景系统参数
 * 优先级：URL参数(scene_id/scope_id) > localStorage > 默认空值
 * 深链进入时须以 URL 为准，才能正确临时切换场景（同时由选择器回写 localStorage）
 */
export const getSceneSystemParams = (): SceneSystemParams => {
  if (activeSceneSelection) {
    return activeSceneSelection;
  }

  const fromUrl = getParamsFromUrl();
  const fromStorage = getParamsFromStorage();

  // 用户刚切换场景时，localStorage 已更新但 URL 可能仍是旧值
  if (fromUrl && fromStorage && isRecentSceneSwitch()) {
    const urlKey = getSelectionSceneKey(fromUrl);
    const storageKey = getSelectionSceneKey(fromStorage);
    if (urlKey && storageKey && urlKey !== storageKey) {
      return fromStorage;
    }
  }

  if (fromUrl) {
    return fromUrl;
  }

  const fromStorageFallback = getParamsFromStorage();
  if (fromStorageFallback) {
    return fromStorageFallback;
  }

  return {
    scope_id: '',
    scope_type: '',
  };
};

/** 当前具体场景的数字 ID。跨场景、系统范围和不合法 ID 不返回。 */
export const getConcreteSceneId = (): number | undefined => {
  const { scope_type: scopeType, scope_id: scopeId } = getSceneSystemParams();
  if (scopeType !== 'scene' || !scopeId) return undefined;
  const sceneId = Number(scopeId);
  return Number.isInteger(sceneId) && sceneId > 0 ? sceneId : undefined;
};

export interface SceneSystemScopeParams {
  scope_type?: string;
  scope_id?: string;
}

export interface ToolDetailScopeQuery {
  scene_id?: number;
  system_id?: string;
}

/** 跨场景/跨系统时工具级的默认值覆盖上下文 */
export type ToolDetailOverrideContext = ToolDetailScopeQuery;

/**
 * @desc 从工具 visibility 推断覆盖上下文（仅单场景/单系统时兜底）
 */
export const resolveToolOverrideContextFromTool = (
  tool: { visibility?: { scene_ids?: number[]; system_ids?: Array<string | number> } },
  scopeType?: string,
): ToolDetailOverrideContext => {
  if (scopeType === 'cross_scene') {
    const sceneIds = (tool.visibility?.scene_ids || []).filter(id => id > 0);
    if (sceneIds.length === 1) {
      return { scene_id: sceneIds[0] };
    }
  }
  if (scopeType === 'cross_system') {
    const systemIds = tool.visibility?.system_ids || [];
    if (systemIds.length === 1) {
      return { system_id: String(systemIds[0]) };
    }
  }
  return {};
};

/**
 * @desc 根据可见范围参数组装工具详情请求的 scene_id / system_id
 * 用于后端按场景/系统覆盖平台工具的可见范围默认值
 */
export const getToolDetailScopeQuery = (
  scopeParams?: SceneSystemScopeParams,
  overrideContext?: ToolDetailOverrideContext,
): ToolDetailScopeQuery => {
  const params = resolveToolDetailScopeParams(scopeParams);
  if (params.scope_type === 'scene' && params.scope_id) {
    const sceneId = Number(params.scope_id);
    if (!Number.isNaN(sceneId)) {
      return { scene_id: sceneId };
    }
  }
  if (params.scope_type === 'system' && params.scope_id) {
    return { system_id: String(params.scope_id) };
  }
  if (overrideContext?.scene_id !== undefined) {
    return { scene_id: overrideContext.scene_id };
  }
  if (overrideContext?.system_id) {
    return { system_id: overrideContext.system_id };
  }
  return {};
};

/**
 * @desc 解析工具详情请求用的可见范围（props 未就绪时回退 URL/localStorage）
 */
export const resolveToolDetailScopeParams = (scopeParams?: SceneSystemScopeParams): SceneSystemScopeParams => {
  const propsScope = scopeParams ?? {};
  if (
    (propsScope.scope_type === 'scene' || propsScope.scope_type === 'system')
    && propsScope.scope_id
  ) {
    return propsScope;
  }
  const globalScope = getSceneSystemParams();
  if (
    globalScope.scope_id
    && (globalScope.scope_type === 'scene' || globalScope.scope_type === 'system')
  ) {
    return globalScope;
  }
  if (propsScope.scope_type) {
    return propsScope;
  }
  return globalScope;
};

/** 工具列表/标签接口所需的可见范围参数（scope_type 为后端必填） */
export const getToolListScopeParams = (extra?: {
  status?: string | string[];
}) => {
  const { scope_type: scopeType, scope_id: scopeId } = getSceneSystemParams();
  return {
    scope_type: scopeType || 'cross_scene',
    ...(scopeId ? { scope_id: scopeId } : {}),
    ...extra,
  };
};

const AI_ASSISTANT_SCOPE_TYPES = new Set([
  'cross_scene',
  'cross_system',
  'scene',
  'system',
]);

export type AiAssistantScopeFields = {
  scope_type?: 'cross_scene' | 'cross_system' | 'scene' | 'system';
  scope_id?: string;
};

/**
 * AI 助手列表查询的 scope 字段（与检索页 scope 协议一致）。
 * - scene / system 必须带 scope_id，否则省略整组避免 400
 * - cross_* 只传 scope_type，不带空 scope_id
 */
export const buildAiAssistantScopeFields = (): AiAssistantScopeFields => {
  const { scope_type: scopeType, scope_id: scopeId } = getSceneSystemParams();
  if (!scopeType || !AI_ASSISTANT_SCOPE_TYPES.has(scopeType)) {
    return {};
  }
  if (scopeType === 'scene' || scopeType === 'system') {
    if (!scopeId) return {};
    return {
      scope_type: scopeType as 'scene' | 'system',
      scope_id: scopeId,
    };
  }
  return { scope_type: scopeType as 'cross_scene' | 'cross_system' };
};

/** @deprecated 使用 buildAiAssistantScopeFields */
export const buildAiUserIntentScopeFields = buildAiAssistantScopeFields;

/**
 * AI 助手会话/分组绑定的具体 scope（当前场景选择器）。
 * 创建、移动、清空只接受 scene / system；cross_* 或 scope 未就绪时返回 null。
 */
export const getAiAssistantConcreteScope = (): { scope_type: 'scene' | 'system'; scope_id: string } | null => {
  const { scope_type: scopeType, scope_id: scopeId } = buildAiAssistantScopeFields();
  if ((scopeType === 'scene' || scopeType === 'system') && scopeId) {
    return { scope_type: scopeType, scope_id: scopeId };
  }
  return null;
};

/** 场景/系统维度需等 scope_id 就绪后再请求工具详情，避免先发无参请求 */
export const isToolDetailScopeReady = (scopeParams?: SceneSystemScopeParams): boolean => {
  const scope = resolveToolDetailScopeParams(scopeParams);
  if (!scope.scope_type) return false;
  if (scope.scope_type === 'scene' || scope.scope_type === 'system') {
    return !!scope.scope_id;
  }
  return true;
};
