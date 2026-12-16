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
import type ParseSqlModel from '@model/tool/parse-sql';
import type ToolDetailModel from '@model/tool/tool-detail';
import type ToolInfoModel from '@model/tool/tool-info';
import type {
  CreatePlatformToolPayload,
  DataSourceInfo,
  DataSourceQueryPayload,
  EditModelParseSqlParams,
  ParseSqlParams,
  SceneToolWritePayload,
  ToolDebugPayload,
  ToolExecutePayload,
  ToolExecutionQuery,
  UpdatePlatformToolPayload,
  UpdateSceneToolPayload,
} from '@model/tool/tool-manage-types';

import Request, {
  type IRequestPayload,
} from '@utils/request';
import { processedParams } from '@utils/request/lib/utils';

import ModuleBase from './module-base';

import { getSceneSystemParams } from '@/utils/assist/scene-system-params';


class ToolManage extends ModuleBase {
  constructor() {
    super();
    this.module = '/api/v1';
  }
  // 获取工具列表（不再分页，直接返回数组）
  getToolsList(params: {
    keyword?: string,
    scope_type?: string,
    scope_id?: string,
    binding_type?: string,
    status?: string[],
    sort?: string[],
    my_created?: boolean,
    recent_used?: boolean,
  }) {
    return Request.get<Array<ToolInfoModel>>(`${this.path}/tool/?${processedParams(params).toString()}`);
  }
  // 获取工具tag列表
  getToolTags(params?: {
    scope_type?: string,
    scope_id?: string,
    status?: string[],
  }) {
    const sceneParams = getSceneSystemParams();
    const { scope_type: paramScopeType, scope_id: paramScopeId, ...rest } = params || {};
    const scopeType = paramScopeType || sceneParams.scope_type || 'cross_scene';
    const isSingleScope = scopeType === 'scene' || scopeType === 'system';
    const scopeId = paramScopeId || (isSingleScope ? sceneParams.scope_id : '');
    const mergedParams = {
      ...rest,
      scope_type: scopeType,
      ...(scopeId ? { scope_id: scopeId } : {}),
    };
    const query = `?${processedParams(mergedParams).toString()}`;
    return Request.get<Array<{
      tag_id: string;
      tag_name: string;
      tool_count: number,
    }>>(`${this.path}/tool/tags/${query}`);
  }
  // 创建场景级工具
  createSceneTool(params: SceneToolWritePayload) {
    const sceneId = getSceneSystemParams().scope_id;
    return Request.post(`${this.path}/tool/scene/?scene_id=${sceneId}`, {
      params: {
        ...params,
        scene_id: sceneId,
      },
    });
  }
  // 解析sql
  parseSql(params: ParseSqlParams) {
    return Request.post<ParseSqlModel>(`${this.path}/tool/sql_analyse/`, {
      params,
    });
  }
  // 编辑模式解析sql
  editModelParseSql(params: EditModelParseSqlParams) {
    return Request.post<ParseSqlModel>(`${this.path}/tool/${params.uid}/sql_analyse_with_tool/`, {
      params,
    });
  }
  // 获取工具详情
  getToolsDetail(params: {
    uid: string,
    scene_id?: number,
    system_id?: string,
  }) {
    const { uid, ...queryParams } = params;
    const query = Object.keys(queryParams).length > 0
      ? `?${processedParams(queryParams).toString()}`
      : '';
    return Request.get<ToolDetailModel>(`${this.path}/tool/${uid}/${query}`);
  }
  // 编辑工具
  updateSceneTool(params: UpdateSceneToolPayload) {
    const sceneId = getSceneSystemParams().scope_id;
    return Request.put(`${this.path}/tool/scene/${params.uid}/?scene_id=${sceneId}`, {
      params: {
        ...params,
        scene_id: sceneId,
      },
    });
  }
  // 获取全部工具
  getAllTools(params?: {
    scope_type?: string,
    scope_id?: string,
    status?: string[],
    namespace?: string,
  }) {
    // scope_type 为后端必填；无参/空参调用时回退当前场景/系统，避免 /tool/all/? 空查询 500
    // 跨场景/跨系统不要回填残留 scene_id，否则平台策略工具名匹配会空
    const sceneParams = getSceneSystemParams();
    const { scope_type: paramScopeType, scope_id: paramScopeId, ...rest } = params || {};
    const scopeType = paramScopeType || sceneParams.scope_type || 'cross_scene';
    const isSingleScope = scopeType === 'scene' || scopeType === 'system';
    const scopeId = paramScopeId || (isSingleScope ? sceneParams.scope_id : '');
    const mergedParams = {
      ...rest,
      scope_type: scopeType,
      ...(scopeId ? { scope_id: scopeId } : {}),
    };
    const query = `?${processedParams(mergedParams).toString()}`;
    return Request.get<Array<ToolDetailModel>>(`${this.path}/tool/all/${query}`);
  }
  // 广场点击工具卡片或打开工作台时记录最近使用。无请求体，失败不提示。
  recordRecentUsage(uid: string) {
    return Request.post<{ recorded: boolean }>(`${this.path}/tool/${uid}/recent_usage/`, {
      payload: {
        silent: true,
        catchError: true,
      },
    });
  }
  // 工具执行。uid 仍留在请求体里，避免影响存量 SQL / 图表执行。
  getToolsExecute(params: ToolExecutePayload, payload = {} as IRequestPayload) {
    return Request.post(`${this.path}/tool/${params.uid}/execute/`, { params, payload });
  }
  // 工具调试
  getToolsDebug(params: ToolDebugPayload) {
    return Request.post(`${this.path}/tool/tool_execute_debug/`, { params });
  }
  // 删除场景级工具
  deleteSceneTool(params: {
    uid: string,
    scene_id: number,
  }) {
    return Request.delete(`${this.path}/tool/scene/${params.uid}/`, { params });
  }
  // 启用/停用场景级工具
  publishPlatformTool(params: {
    uid: string,
    scene_id: number,
    status?: 'published' | 'unpublished',
  }) {
    return Request.post(`${this.path}/tool/scene/${params.uid}/publish/`, {
      params: {
        uid: params.uid,
        scene_id: params.scene_id,
        ...(params.status ? { status: params.status } : {}),
      },
    });
  }
  // 编辑平台级工具
  updatePlatformTool(params: UpdatePlatformToolPayload) {
    return Request.put(`${this.path}/tool/platform/${params.uid}/`, {
      params: {
        ...params,
      },
    });
  }
  // 创建平台级工具
  createPlatformTool(params: CreatePlatformToolPayload) {
    return Request.post(`${this.path}/tool/platform/`, {
      params,
    });
  }
  // 删除平台级工具
  deletePlatformTool(params: { uid: string }) {
    return Request.delete(`${this.path}/tool/platform/${params.uid}/`);
  }
  // 启用/停用平台级工具
  publishPlatformToolStatus(params: { id: string, status: 'published' | 'unpublished' }) {
    return Request.post(`${this.path}/tool/platform/${params.id}/publish/`, {
      params: {
        id: params.id,
        status: params.status,
      },
    });
  }
  // 收藏/取消收藏工具
  toggleFavorite(params: {
    uid: string,
    favorite: boolean,
  }) {
    return Request.put(`${this.path}/tool/${params.uid}/favorite/`, {
      params: {
        favorite: params.favorite,
      },
    });
  }
  // 获取图表列表
  getChartLists() {
    return Request.get<Array<{
      uid: string;
      name: string;
      share: Array<{
        uid: string;
        name: string;
      }>,
    }>>(`bkvision${this.module}/share/share_list/`);
  }
  // 获取报表列表
  getReportLists(params: {
    share_uid: string,
  }) {
    return Request.get(`bkvision${this.module}/share/share_detail/?share_uid=${params.share_uid}`);
  }
  // 获取工具输入变量候选选项（如 cc_ids 业务列表）
  getInputVariableCandidates(params: {
    uid: string,
    raw_name: string,
  }) {
    return Request.post<Array<{ id: number | string; name: string }>>(
      `${this.path}/tool/input_variable_candidates/`,
      { params },
    );
  }
  // 当前登录人的执行记录
  getExecutions(params: ToolExecutionQuery) {
    return Request.get(`${this.path}/tool/executions/?${processedParams(params).toString()}`);
  }
  // 一次执行的详情
  getExecutionDetail(executionId: string) {
    return Request.get(`${this.path}/tool/executions/${executionId}/`);
  }
  executionAttachmentUrl(
    attachmentId: string,
    disposition: 'inline' | 'attachment' = 'attachment',
    exportFormat?: string,
  ) {
    const prefix = (window.PROJECT_CONFIG.AJAX_URL_PREFIX || '').replace(/\/$/, '');
    const query = new URLSearchParams({ disposition });
    if (exportFormat) query.set('export_format', exportFormat);
    return `${prefix}/${this.path.replace(/^\//, '')}/tool/execution_attachments/${attachmentId}/?${query.toString()}`;
  }
  // 管理端已授权数据源
  getDataSources(params: { scene_id?: number } = {}) {
    const query = processedParams(params).toString();
    const suffix = query ? `?${query}` : '';
    return Request.get<Array<DataSourceInfo>>(`${this.path}/tool/data_sources/${suffix}`);
  }
  // 按依赖查询动态候选
  queryDataSource(params: DataSourceQueryPayload) {
    return Request.post<{ items: Array<{ value: string | number | boolean; label: string }> }>(
      `${this.path}/tool/data_sources/query/`,
      { params, payload: { catchError: true } },
    );
  }
}

export default new ToolManage();
