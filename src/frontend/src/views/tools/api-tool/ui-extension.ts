/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited, a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and
  limitations under the License.
*/

/**
 * API 工具正式协议。
 * 用途走顶层 display_purpose，轮询走 output_config.polling，
 * 游戏业务和游戏账号保存为 dynamic_select。
 */

import { syncSelectorBindings } from './selector-link';

export type UsageScene = '' | 'data_query' | 'data_analysis';

export type GameFieldCategory = 'game_business' | 'game_account';

export interface SelectorBinding {
  mode?: 'all' | 'by_person';
  source_raw_name?: string;
  data_source_uid?: string;
  param_bindings?: Record<string, string>;
}

export interface SelectorMeta {
  field_category: GameFieldCategory;
  binding: SelectorBinding | null;
}

export interface PollExtraParam {
  name: string;
  source: 'fixed' | 'response_field';
  value: string;
}

export interface ResponseConfig {
  mode: 'sync' | 'async';
  result_mode: 'poll' | 'callback';
  method: 'GET' | 'POST';
  url: string;
  interval_seconds: number;
  task_id_position: 'query' | 'body' | 'path';
  task_id_path: string;
  task_id_name: string;
  extra_params: PollExtraParam[];
  status_path: string;
  success_value: string;
  failure_value: string;
  result_path: string;
  timeout_minutes: number;
}

export interface ApiToolUi {
  usage_scene?: UsageScene;
  response_config?: ResponseConfig;
  selectors?: Record<string, SelectorMeta>;
}

export interface ResultFile {
  id: string;
  name: string;
  description: string;
  previewable: boolean;
  kind: 'html' | 'markdown' | 'image' | 'zip' | 'other';
  url?: string;
  downloadUrl?: string;
  exportFormats?: string[];
  content?: string;
}

export interface UsageCopy {
  conditionTitle: string;
  actionText: string;
  resultTitle: string;
  legacy: boolean;
}

const UI_KEY = 'ui';

export const createResponseConfig = (): ResponseConfig => ({
  mode: 'sync',
  result_mode: 'poll',
  method: 'GET',
  url: '',
  interval_seconds: 10,
  task_id_position: 'query',
  task_id_path: '',
  task_id_name: 'task_id',
  extra_params: [],
  status_path: '',
  success_value: '',
  failure_value: '',
  result_path: '',
  timeout_minutes: 1440,
});

export const usageCopy = (scene?: string | null): UsageCopy => {
  if (scene === 'data_analysis') {
    return {
      conditionTitle: '分析条件',
      actionText: '分析',
      resultTitle: '分析结果',
      legacy: false,
    };
  }
  if (scene === 'data_query') {
    return {
      conditionTitle: '查询条件',
      actionText: '查询',
      resultTitle: '查询结果',
      legacy: false,
    };
  }
  return {
    conditionTitle: '查询输入',
    actionText: '查询',
    resultTitle: '查询结果',
    legacy: true,
  };
};

export const usageHint = (scene: UsageScene) => {
  if (scene === 'data_query') return '查找已有信息，如员工资料';
  if (scene === 'data_analysis') return '根据输入生成分析结果，如生成员工行为报告';
  return '';
};

export const readUi = (config: any): ApiToolUi => {
  const ui = config?.output_config?.result_schema?.[UI_KEY];
  return ui && typeof ui === 'object' ? ui : {};
};

export const purposeToScene = (purpose?: string | null): UsageScene => {
  if (purpose === 'analysis' || purpose === 'data_analysis') return 'data_analysis';
  if (purpose === 'query' || purpose === 'data_query' || purpose === '' || purpose == null) return 'data_query';
  return '';
};

export const sceneToPurpose = (scene?: string | null): 'query' | 'analysis' => (
  scene === 'data_analysis' || scene === 'analysis' ? 'analysis' : 'query'
);

export const readUsageScene = (config: any, displayPurpose?: string | null): UsageScene => {
  if (displayPurpose === 'analysis' || displayPurpose === 'data_analysis') return 'data_analysis';
  if (displayPurpose === 'query' || displayPurpose === 'data_query') return 'data_query';
  const scene = readUi(config).usage_scene;
  if (scene === 'data_query' || scene === 'data_analysis') return scene;
  // 旧工具没有使用场景字段时按数据查询
  return 'data_query';
};

const fromPolling = (output: any): Partial<ResponseConfig> => {
  const polling = output?.polling || {};
  const request = polling.poll_request || {};
  const response = polling.poll_response || {};
  const parameters = Array.isArray(request.parameters) ? request.parameters : [];
  const taskParam = parameters.find((item: any) => item?.source === 'task_id') || parameters[0] || {};
  const extras = parameters.filter((item: any) => item && item !== taskParam && item.source !== 'task_id');
  return {
    mode: output?.response_mode === 'async' ? 'async' : 'sync',
    method: request.method === 'POST' ? 'POST' : 'GET',
    url: request.url || '',
    interval_seconds: Number(polling.poll_interval_seconds || 10),
    task_id_position: taskParam.position || 'query',
    task_id_path: polling.task_id_path || '',
    task_id_name: taskParam.name || 'task_id',
    extra_params: extras.map((item: any) => ({
      name: item.name || '',
      source: item.source === 'literal' ? 'fixed' : 'response_field',
      value: item.source === 'literal' ? (item.value || '') : (item.path || ''),
    })),
    status_path: response.status_path || '',
    result_path: response.result_path || '',
    success_value: Array.isArray(response.success_values) ? String(response.success_values[0] || '') : '',
    failure_value: Array.isArray(response.failure_values) ? String(response.failure_values[0] || '') : '',
    timeout_minutes: Number(polling.timeout_minutes || 1440),
  };
};

export const readResponseConfig = (config: any): ResponseConfig => {
  const output = config?.output_config;
  if (output?.response_mode || output?.polling) {
    return { ...createResponseConfig(), ...fromPolling(output) };
  }
  return {
    ...createResponseConfig(),
    ...(readUi(config).response_config || {}),
  };
};

export const toPolling = (config: ResponseConfig) => ({
  task_id_path: config.task_id_path.trim(),
  poll_interval_seconds: Number(config.interval_seconds),
  timeout_minutes: Number(config.timeout_minutes),
  poll_request: {
    url: config.url.trim(),
    method: config.method,
    parameters: [
      {
        name: config.task_id_name.trim(),
        position: config.task_id_position,
        source: 'task_id',
      },
      ...config.extra_params.map(item => ({
        name: item.name.trim(),
        position: config.method === 'GET' ? 'query' : 'body',
        source: item.source === 'fixed' ? 'literal' : 'submit_response',
        ...(item.source === 'fixed' ? { value: item.value } : { path: item.value }),
      })),
    ],
  },
  poll_response: {
    status_path: config.status_path.trim(),
    success_values: [config.success_value.trim()],
    failure_values: [config.failure_value.trim()],
    ...(config.result_path.trim() ? { result_path: config.result_path.trim() } : {}),
  },
});

const selectorKey = (item: any) => item?.raw_name || item?.var_name || '';

export const unpackInputVariables = (
  list: any[] = [],
  config?: any,
) => {
  const selectors = readUi(config).selectors || {};
  const dynamicNames = new Set(list
    .filter(item => item?.field_category === 'dynamic_select' && item?.data_source?.uid)
    .map(item => item.raw_name));
  const personNames = new Set(list
    .filter(item => item?.field_category === 'person_select' || item?.field_category === 'single_person_select')
    .map(item => item.raw_name));
  const unpacked = list.map((item) => {
    if (item?.field_category === 'dynamic_select' && item.data_source?.uid) {
      const bindings = item.data_source.param_bindings || {};
      const values = Object.values(bindings).filter((value): value is string => typeof value === 'string');
      const platformRaw = values.find(value => dynamicNames.has(value)) || '';
      const personRaw = values.find(value => personNames.has(value)) || '';
      return {
        ...item,
        field_category: platformRaw ? 'game_account' : 'game_business',
        selector_binding: {
          data_source_uid: item.data_source.uid,
          param_bindings: bindings,
          source_raw_name: platformRaw || personRaw,
          mode: personRaw ? 'by_person' : 'all',
        },
      };
    }
    const meta = selectors[selectorKey(item)] || selectors[item.raw_name];
    if (!meta) return item;
    return {
      ...item,
      field_category: meta.field_category,
      selector_binding: meta.binding || {},
    };
  });
  return syncSelectorBindings(unpacked);
};

export const stampUsageScene = (config: any) => JSON.parse(JSON.stringify(config || {}));

export interface ExtraParamError {
  name: string;
  value: string;
}

export const extraParamErrors = (params: PollExtraParam[] = []): ExtraParamError[] => {
  const names = params.map(item => item.name.trim());
  return params.map((item, index) => {
    const name = names[index];
    let nameError = '';
    if (!name) nameError = '不能为空';
    else if (names.filter(current => current === name).length > 1) nameError = '参数名重复';
    return {
      name: nameError,
      value: item.value.trim() ? '' : '不能为空',
    };
  });
};

const extraParamConfigError = (config: ResponseConfig) => {
  const extraErrors = extraParamErrors(config.extra_params);
  if (extraErrors.some(item => item.name === '不能为空' || item.value === '不能为空')) return '请补齐附加参数';
  if (extraErrors.some(item => item.name === '参数名重复')) return '附加参数名不能重复';
  return '';
};

// 轮询试发只拦真正发请求需要的项。状态路径和成功/失败值留给保存与完整调试。
export const validatePollSampleConfig = (config: ResponseConfig, taskId = '') => {
  if (config.mode !== 'async') return '';
  if (!config.url.trim()) return '请填写轮询查询 URL';
  if (!taskId.trim()) return '请填写任务 ID';
  return extraParamConfigError(config);
};

export const validateResponseConfig = (config: ResponseConfig) => {
  if (config.mode !== 'async') return '';
  if (!config.url.trim()) return '请填写轮询查询 URL';
  const interval = Number(config.interval_seconds);
  if (!Number.isInteger(interval) || interval < 10 || interval > 3600) return '轮询间隔需为 10 至 3600 的整数';
  if (!config.task_id_path.trim() || !config.task_id_name.trim()) return '请填写任务 ID 取值路径和参数名';
  if (!config.status_path.trim()) return '请填写任务状态路径';
  if (!config.success_value.trim() || !config.failure_value.trim()) return '请填写成功和失败状态值';
  if (config.success_value.trim() === config.failure_value.trim()) return '成功和失败状态值不能相同';
  const timeout = Number(config.timeout_minutes);
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 10080) return '等待上限需为 1 至 10080 的整数';
  return extraParamConfigError(config);
};

export const validateDynamicFields = (list: any[] = []) => {
  const missing = list.find(item => (
    item?.field_category === 'game_business' || item?.field_category === 'game_account'
  ) && !item?.selector_binding?.data_source_uid);
  return missing ? '请为游戏业务或游戏账号选择数据源' : '';
};

export const packApiToolConfig = (live: any, lastDebugExecutionId = '') => {
  const cloned = JSON.parse(JSON.stringify(live || {}));
  const responseConfig: ResponseConfig = live?.response_config || createResponseConfig();
  cloned.input_variable = syncSelectorBindings(cloned.input_variable || []).map((item: any) => {
    const next = { ...item };
    if (!String(next.display_name || '').trim() && next.var_name) {
      next.display_name = next.var_name;
    }
    if (next.field_category === 'game_business' || next.field_category === 'game_account') {
      const binding = next.selector_binding || {};
      next.field_category = 'dynamic_select';
      next.data_source = {
        uid: binding.data_source_uid || '',
        param_bindings: binding.param_bindings || {},
      };
    }
    delete next.selector_binding;
    delete next.isPass;
    delete next.isDefaultValuePass;
    return next;
  });
  if (!cloned.output_config) cloned.output_config = {};
  cloned.output_config.response_mode = responseConfig.mode === 'async' ? 'async' : 'sync';
  if (responseConfig.mode === 'async') {
    cloned.output_config.polling = toPolling(responseConfig);
    cloned.output_config.enable_pagination = false;
  } else {
    delete cloned.output_config.polling;
  }
  if (lastDebugExecutionId) {
    cloned.output_config.last_debug_execution_id = lastDebugExecutionId;
  } else {
    delete cloned.output_config.last_debug_execution_id;
  }
  if (cloned.output_config.result_schema && typeof cloned.output_config.result_schema === 'object') {
    delete cloned.output_config.result_schema[UI_KEY];
  }
  cloned.output_config.groups = (cloned.output_config.groups || [])
    .map((group: any) => ({
      ...group,
      output_fields: (group.output_fields || []).filter((field: any) => {
        const fieldType = field?.field_config?.field_type;
        return fieldType === 'table' || fieldType === 'kv';
      }),
    }))
    .filter((group: any) => (group.output_fields || []).length > 0);
  delete cloned.response_config;
  return cloned;
};

const hasPaginationField = (field: any) => !!(
  field
  && typeof field === 'object'
  && String(field.json_path || '').trim()
);

const hasPaginationParam = (param: any) => !!(
  param
  && String(param.raw_name || '').trim()
  && String(param.var_name || '').trim()
);

const isCompletePaginationRow = (row: any) => (
  hasPaginationField(row?.list_field)
  && hasPaginationField(row?.total_field)
  && hasPaginationParam(row?.page_param)
  && hasPaginationParam(row?.page_size_param)
  && String(row?.position || '').trim()
  && row?.default_page !== null
  && row?.default_page !== undefined
  && String(row.default_page) !== ''
  && Number(row.default_page) >= 0
  && Number(row?.default_page_size) > 0
);

/** 调试/试发只发送完整分页行；未完成草稿留在页面，不写回保存包。 */
export const sanitizePaginationForDebug = (config: any) => {
  const output = config?.output_config;
  if (!output) return config;
  if (!output.enable_pagination) {
    output.pagination_config = [];
    return config;
  }
  const completeRows = (Array.isArray(output.pagination_config) ? output.pagination_config : [])
    .filter(isCompletePaginationRow);
  if (!completeRows.length) {
    output.enable_pagination = false;
    output.pagination_config = [];
    return config;
  }
  output.pagination_config = completeRows;
  return config;
};

const asFile = (item: any, index: number): ResultFile | null => {
  if (!item || typeof item !== 'object') return null;
  const name = item.name || item.filename || item.file_name || item.title;
  const url = item.url || item.download_url || item.file_url;
  const content = typeof item.content === 'string' ? item.content : undefined;
  if (!name || (!url && !content)) return null;
  const rawKind = String(item.kind || item.file_type || item.type || '').toLowerCase();
  const lowerName = String(name).toLowerCase();
  let kind: ResultFile['kind'] = 'other';
  if (rawKind.startsWith('image/') || /\.(png|jpe?g|gif|webp)$/i.test(lowerName)) kind = 'image';
  else if (rawKind.includes('html') || lowerName.endsWith('.html')) kind = 'html';
  else if (rawKind.includes('markdown') || rawKind === 'md' || lowerName.endsWith('.md')) kind = 'markdown';
  else if (rawKind.includes('zip') || lowerName.endsWith('.zip')) kind = 'zip';
  const isCsv = rawKind.includes('csv') || lowerName.endsWith('.csv');
  const previewable = !isCsv && (
    item.previewable === true || kind === 'html' || kind === 'markdown' || kind === 'image'
  );
  return {
    id: String(item.id || `${name}-${index}`),
    name: String(name),
    description: String(item.description || item.summary || (previewable ? '' : '不可预览，仅支持下载')),
    previewable,
    kind,
    url: url ? String(url) : undefined,
    downloadUrl: url ? String(url) : undefined,
    exportFormats: Array.isArray(item.export_formats) ? item.export_formats.map((format: unknown) => String(format)) : [],
    content,
  };
};

const fileLists = (payload: any): any[] => {
  if (!payload || typeof payload !== 'object') return [];
  const candidates = [
    payload.files,
    payload.result_files,
    payload.data?.files,
    payload.result?.files,
  ];
  return candidates.find(item => Array.isArray(item)) || [];
};

export const extractResultFiles = (payload: unknown): ResultFile[] => fileLists(payload)
  .map(asFile)
  .filter((item): item is ResultFile => !!item);

export const collectJsonPaths = (value: unknown, prefix = ''): string[] => {
  if (Array.isArray(value)) {
    return value.flatMap((item, index) => {
      const path = `${prefix}[${index}]`;
      if (item && typeof item === 'object') return [path, ...collectJsonPaths(item, path)];
      return [path];
    });
  }
  if (value && typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) => {
      const path = prefix ? `${prefix}.${key}` : key;
      if (child && typeof child === 'object') return [path, ...collectJsonPaths(child, path)];
      return [path];
    });
  }
  return [];
};

export const urlPathVars = (url: string) => {
  const matched = url.match(/\{([^{}]+)\}/g) || [];
  return matched.map(item => item.slice(1, -1));
};
