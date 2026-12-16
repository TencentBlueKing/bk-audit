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
import type { IRequestPayload } from '@utils/request';

import ToolInfo from '../model/tool/tool-info';
import type {
  CreatePlatformToolPayload,
  DataSourceQueryPayload,
  EditModelParseSqlParams,
  ParseSqlParams,
  SceneToolWritePayload,
  ToolDebugPayload,
  ToolExecutePayload,
  ToolExecutionQuery,
  UpdatePlatformToolPayload,
  UpdateSceneToolPayload,
} from '../model/tool/tool-manage-types';

import ToolManageSources from '../source/tool-manage';

export default  {
  /**
   * @desc 工具列表（不再分页，直接返回数组）
   * @param { Object } params
   */
  fetchToolsList(params: {
      keyword?: string,
      scope_type?: string,
      scope_id?: string,
      binding_type?: string,
      status?: string[],
      sort?: string[],
      my_created?: boolean,
      recent_used?: boolean,
    }) {
    return ToolManageSources.getToolsList(params).then(({ data }) => data.map(item => new ToolInfo(item)));
  },
  /**
   * @desc tag列表
   * @param { Object } params
   */
  fetchToolTags(params?: {
      scope_type?: string,
      scope_id?: string,
      status?: string[],
    }) {
    return ToolManageSources.getToolTags(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 创建场景级工具
   * @param { Object } params
   */
  createSceneTool(params: SceneToolWritePayload) {
    return ToolManageSources.createSceneTool(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 解析sql
   * @param { Object } params
   */
  parseSql(params: ParseSqlParams) {
    return ToolManageSources.parseSql(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 编辑模式解析sql
   * @param { Object } params
   */
  editModelParseSql(params: EditModelParseSqlParams) {
    return ToolManageSources.editModelParseSql(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 工具详情
   * @param { Object } params
   */
  fetchToolsDetail(params: {
      uid: string,
      scene_id?: number,
      system_id?: string,
    }) {
    return ToolManageSources.getToolsDetail(params).then(({ data }) =>  data);
  },
  /**
   * @desc 编辑场景级工具
   * @param { Object } params
   */
  updateSceneTool(params: UpdateSceneToolPayload) {
    return ToolManageSources.updateSceneTool(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取全部工具
   */
  fetchAllTools(params?: {
    scope_type?: string,
    scope_id?: string,
    status?: string[],
  }) {
    return ToolManageSources.getAllTools(params)
      .then(({ data }) => data);
  },
  /**
     * @desc 工具执行
     * @param { Object } params
     */
  fetchToolsExecute(params: ToolExecutePayload, payload = {} as IRequestPayload) {
    // 保留外壳 message：API 工具下游非 200 时，产品文案在外层 message（code 仍为 0）
    return ToolManageSources.getToolsExecute(params, payload).then(({ data, message }) => ({
      ...data,
      message: message || '',
    }));
  },
  /**
   * @desc 广场点击或打开工作台时记录最近使用。失败不影响打开工具。
   */
  recordRecentUsage(uid: string) {
    return ToolManageSources.recordRecentUsage(uid)
      .then(({ data }) => data)
      .catch(() => ({ recorded: false }));
  },
  /**
     * @desc 工具调试
     * @param { Object } params
     */
  fetchToolsDebug(params: ToolDebugPayload) {
    // 单步试调的三方失败文案在外层 message，内层 http_status 只表示上游状态。
    return ToolManageSources.getToolsDebug(params).then(({ data, message }) => ({
      ...data,
      message: (typeof message === 'string' && message.trim()) ? message : '',
    }));
  },
  /**
     * @desc 删除场景级工具
     * @param { Object } params
     */
  fetchDeleteSceneTool(params: {
      uid: string,
      scene_id: number,
    }) {
    return ToolManageSources.deleteSceneTool(params).then(({ data }) =>  ({
      ...data,
    }));
  },
  /**
     * @desc 启用/停用平台级场景工具
     * @param { Object } params
     */
  publishPlatformTool(params: {
      uid: string,
      scene_id: number,
      status?: 'published' | 'unpublished',
    }) {
    return ToolManageSources.publishPlatformTool(params).then(({ data }) => data);
  },
  /**
     * @desc 编辑平台级工具
     * @param { Object } params - 工具数据（包含 uid）
     */
  updatePlatformTool(params: UpdatePlatformToolPayload) {
    return ToolManageSources.updatePlatformTool(params).then(({ data }) => data);
  },
  /**
     * @desc 创建平台级工具
     * @param { Object } params - 工具数据
     */
  createPlatformTool(params: CreatePlatformToolPayload) {
    return ToolManageSources.createPlatformTool(params).then(({ data }) => data);
  },
  /**
     * @desc 删除平台级工具
     * @param { string } uid - 工具ID
     */
  deletePlatformTool(uid: string) {
    return ToolManageSources.deletePlatformTool({ uid }).then(({ data }) => data);
  },
  /**
     * @desc 启用/停用平台级工具
     * @param { Object } params - { uid, status }
     */
  publishPlatformToolStatus(params: {
     id: string,
     status: 'published' | 'unpublished' }) {
    return ToolManageSources.publishPlatformToolStatus(params).then(({ data }) => data);
  },
  /**
     * @desc 收藏/取消收藏工具
     * @param { Object } params
     */
  toggleFavorite(params: {
      uid: string,
      favorite: boolean,
    }) {
    return ToolManageSources.toggleFavorite(params).then(({ data }) =>  data);
  },
  /**
     * @desc 获取图表列表
     * @param { Object }
     */
  fetchChartLists() {
    return ToolManageSources.getChartLists().then(({ data }) => data)
      .catch(() => 'error');
  },
  /**
     * @desc 获取报表列表
     * @param { Object } params
     */
  fetchReportLists(params: {
      share_uid: string,
    }) {
    return ToolManageSources.getReportLists(params).then(({ data }) => data);
  },
  /**
   * @desc 获取工具输入变量候选选项（如 cc_ids）
   */
  fetchInputVariableCandidates(params: {
      uid: string,
      raw_name: string,
    }) {
    return ToolManageSources.getInputVariableCandidates(params).then(({ data }) => data || []);
  },
  fetchExecutions(params: ToolExecutionQuery) {
    return ToolManageSources.getExecutions(params).then(({ data }) => data);
  },
  fetchExecutionDetail(executionId: string) {
    return ToolManageSources.getExecutionDetail(executionId).then(({ data }) => data);
  },
  executionAttachmentUrl(
    attachmentId: string,
    disposition: 'inline' | 'attachment' = 'attachment',
    exportFormat?: string,
  ) {
    return ToolManageSources.executionAttachmentUrl(attachmentId, disposition, exportFormat);
  },
  fetchDataSources(params: { scene_id?: number } = {}) {
    return ToolManageSources.getDataSources(params).then(({ data }) => data || []);
  },
  queryDataSource(params: DataSourceQueryPayload) {
    return ToolManageSources.queryDataSource(params).then(({ data }) => data);
  },
};
