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
import RiskManageModel from '@model/risk/risk';
import { toWhitelistBody, type WhitelistPayload } from '@model/risk-whitelist/whitelist';

import {
  normalizeRiskListExportFilters,
  type RiskExportSubmitParams,
} from '@hooks/use-risk-export-types';

import RiskManageSource from '../source/risk-manage';

export interface RiskAsyncExportResult {
  export_type: 'async';
  task_id?: string;
  notice_users?: string[];
  total: number;
  message: string;
}

export default {
  /**
   * @desc 获取风险列表
   */
  fetchRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return RiskManageSource.getRiskList(params)
      .then(({ data }) => ({
        ...data,
        results: data.results.map(item => new RiskManageModel(item)),
      }));
  },
  /**
   * @desc 获取正在生成的事件列表
   */
  fetchAddEventList(params: {
    id: string
  }) {
    return RiskManageSource.getAddEventList(params)
      .then(({ data }) => ({
        ...data,
      }));
  },
  /**
   * @desc 编辑风险标题
   */
  updateRiskTitle(params: {
    risk_id: number | string,
    title: string
  }) {
    return RiskManageSource.updateRiskTitle(params).then(({ data }) => data);
  },
  /**
   * @desc 获取待我处理风险列表
   */
  fetchTodoRiskList(params: {
      page: number,
      page_size: number,
      scene_id?: string,
    }) {
    return RiskManageSource.getTodoRiskList(params)
      .then(({ data }) => ({
        ...data,
        results: data.results.map(item => new RiskManageModel(item)),
      }));
  },
  /**
   * @desc 我关注的获取风险列表
   */
  fetchWatchRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return RiskManageSource.getWatchRiskList(params)
      .then(({ data }) => ({
        ...data,
        results: data.results.map(item => new RiskManageModel(item)),
      }));
  },
  /**
   * @desc 获取处理历史风险列表
   */
  fetchProcessedRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return RiskManageSource.getProcessedRiskList(params)
      .then(({ data }) => ({
        ...data,
        results: data.results.map(item => new RiskManageModel(item)),
      }));
  },
  /**
   * @desc 获取待我确认风险列表
   */
  fetchConfirmRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return RiskManageSource.getConfirmRiskList(params)
      .then(({ data }) => ({
        ...data,
        results: data.results.map(item => new RiskManageModel(item)),
      }));
  },
  /**
   * @desc 获取风险可用字段
   */
  fetchFields() {
    return RiskManageSource.getFields()
      .then(({ data }) => data);
  },
  /**
   * @desc 根据策略获取对应的事件字段
   */
  fetchEventFields(params: {
    strategy_ids: string[]
  }) {
    return RiskManageSource.getEventFields(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取风险状态类型
   */
  fetchRiskStatusCommon() {
    return RiskManageSource.getRiskStatusCommon()
      .then(({ data }) => data);
  },
  /**
   * @desc 获取风险标签
   */
  fetchRiskTags(params: Record<string, any>) {
    return RiskManageSource.getRiskTags(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取风险列表
   */
  fetchRiskById(params: {
    id: string
  }) {
    return RiskManageSource.getRiskById(params)
      .then(({ data }) => data);
  },
  /**
  * @desc 获取风险策略信息
  */
  fetchRiskInfo(params: {
    id: string
  }) {
    return RiskManageSource.getRiskInfo(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 人工执行处理套餐
   * @params risk_id
   */
  autoProcess(params: {
    risk_id: string
  }) {
    return RiskManageSource.autoProcess(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 人工关单
   * @params risk_id/description
   */
  close(params: {
    risk_id: string,
    description: string
  }) {
    return RiskManageSource.close(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 强制终止处理套餐
   * @params risk_id
   */
  forceRevokeAutoProcess(params: {
    risk_id: string,
  }) {
    return RiskManageSource.forceRevokeAutoProcess(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 重开单据
   * @params risk_id/new_operators
   */
  reopen(params: {
    risk_id: string,
    new_operators: string[]
  }) {
    return RiskManageSource.reopen(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 重试处理套餐
   * @params risk_id/new_operators
   */
  retryAutoProcess(params: {
    node_id: string,
    risk_id: string
  }) {
    return RiskManageSource.retryAutoProcess(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 更新风险标记 / 标记误报
   */
  updateRiskLabel(params: {
    risk_id: string,
    risk_label: string,
    new_operators?: string[],
    description?: string,
    revoke_process?: boolean,
    whitelist?: WhitelistPayload,
  }) {
    const { whitelist, ...rest } = params;
    return RiskManageSource.updateRiskLabel({
      ...rest,
      ...(whitelist ? { whitelist: toWhitelistBody(whitelist) } : {}),
    })
      .then(({ data }) => data);
  },

  /**
   * @desc 人工转单
   */
  transRisk(params: {
    risk_id: string,
    new_operators: string[],
    description: string
  }) {
    return RiskManageSource.transRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量转单
   */
  batchTransRisk(params: {
    risk_ids: string[],
    new_operators: Array<string | { type: 'user' | 'field', value: string }>,
    description: string
  }) {
    return RiskManageSource.batchTransRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量处理能力检查
   */
  previewBatchActions(params: {
    risk_ids: string[],
  }) {
    return RiskManageSource.previewBatchActions(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 手动发送 BKSEC 工单（单条/批量共用）
   */
  bksecDispatch(params: {
    risk_ids: string[],
  }) {
    return RiskManageSource.bksecDispatch(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量人工关单
   */
  bulkCloseRisk(params: {
    risk_ids: string[],
    description: string,
  }) {
    return RiskManageSource.bulkCloseRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量处理套餐
   */
  bulkAutoProcessRisk(params: {
    risk_ids: string[],
    pa_id: number,
    pa_params: Record<string, any>,
    auto_close_risk: boolean,
  }) {
    return RiskManageSource.bulkAutoProcessRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量标记误报
   */
  bulkMisreportRisk(params: {
    risk_ids: string[],
    description: string,
    revoke_process?: boolean,
    whitelist?: WhitelistPayload,
  }) {
    const { whitelist, ...rest } = params;
    return RiskManageSource.bulkMisreportRisk({
      ...rest,
      ...(whitelist ? { whitelist: toWhitelistBody(whitelist) } : {}),
    })
      .then(({ data }) => data);
  },

  /**
   * @desc 批量解除误报
   */
  bulkUnmisreportRisk(params: {
    risk_ids: string[],
    new_operators: Array<{ type: 'user', value: string }>,
  }) {
    return RiskManageSource.bulkUnmisreportRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 确认风险
   */
  confirmRisk(params: {
    risk_id: string | number,
    description?: string,
  }) {
    return RiskManageSource.confirmRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 确认为误报（可带 whitelist，仅 false_positive）
   */
  confirmAsMisreport(params: {
    risk_id: string | number,
    description?: string,
    whitelist?: WhitelistPayload,
  }) {
    const { whitelist, ...rest } = params;
    return RiskManageSource.confirmAsMisreport({
      ...rest,
      ...(whitelist ? { whitelist: toWhitelistBody(whitelist) } : {}),
    })
      .then(({ data }) => data);
  },

  /**
   * @desc 批量确认风险单
   */
  batchConfirmRisk(params: {
    risk_ids: string[],
    description?: string,
  }) {
    return RiskManageSource.batchConfirmRisk(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 批量确认为误报（可带 whitelist，仅 false_positive）
   */
  batchConfirmAsMisreport(params: {
    risk_ids: string[],
    description?: string,
    whitelist?: WhitelistPayload,
  }) {
    const { whitelist, ...rest } = params;
    return RiskManageSource.batchConfirmAsMisreport({
      ...rest,
      ...(whitelist ? { whitelist: toWhitelistBody(whitelist) } : {}),
    })
      .then(({ data }) => data);
  },

  /**
   * @desc 批量导出
   */
  batchExport(params: Omit<RiskExportSubmitParams, 'async'>) {
    return RiskManageSource.batchExport(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 异步批量导出（HTTP 202）
   */
  batchAsyncExport(params: Omit<RiskExportSubmitParams, 'async'>) {
    return RiskManageSource.batchAsyncExport(params)
      .then(({ data }) => data as RiskAsyncExportResult);
  },

  /**
   * @desc 风险批量导出（按同步/异步分流）
   */
  submitRiskExport(params: RiskExportSubmitParams) {
    const { async: isAsync, risk_view_type, filters } = params;
    const payload: Omit<RiskExportSubmitParams, 'async'> = { risk_view_type };
    if (filters) {
      payload.filters = normalizeRiskListExportFilters(filters);
    } else if (params.risk_ids?.length) {
      payload.risk_ids = params.risk_ids;
    }
    if (isAsync) {
      return RiskManageSource.batchAsyncExport(payload)
        .then(({ data }) => data as RiskAsyncExportResult);
    }
    return RiskManageSource.batchExport(payload)
      .then(({ data }) => data);
  },
  /**
   * @desc 手动增加事件
   */
  addEvent(params: Record<string, any>) {
    return RiskManageSource.addEvent(params)
      .then(({ data }) => data);
  },

  /**
   * @desc 获取报告风险变量列表
   */
  getReportRiskVar(params:  Record<string, any>) {
    return RiskManageSource.getReportRiskVar(params)
      .then(({ data }) => data);
  },
  /**
   * @desc AI智能体预览
   */
  getAiPreview(params: {
    id: string,
    risk_id: string,
    ai_variables: Array<{
      name: string,
      prompt_template: string
    }>
  }) {
    return RiskManageSource.getAiPreview(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 报告预览
   */
  getReportPreview(params: {
    risk_id: string,
    report_config: {
      template: string,
      frontend_template: string,
      ai_variables: Array<{
        name: string,
        prompt_template: string
      }>
    }
  }) {
    return RiskManageSource.getReportPreview(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 查询任务结果
   */
  getTaskRiskReport(params: {
    task_id: string,
  }) {
    return RiskManageSource.getTaskRiskReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 自然语言转风险筛选条件（nl2risk_filter）
   */
  nl2RiskFilter(params: {
    query: string,
    tags?: Array<{ id: number; name: string }>,
    strategies?: Array<{ id: number; name: string }>,
    scenes?: Array<{ id: number; name: string }>,
    scope_type?: string,
    scope_id?: string,
  }) {
    return RiskManageSource.nl2RiskFilter(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取智能分析列表
   */
  fetchNl2RiskFilterLog(params: {
    end_time?: string,
    page: number,
    page_size: number,
    risk_view_type?: string,
    start_time?: string,
    status?: string,
  }) {
    return RiskManageSource.getNl2RiskFilterLog(params)
      .then(({ data }) => data);
  },
  getAiAnalyseList() {
    return RiskManageSource.getAiAnalyseList()
      .then(({ data }) => data);
  },
  /**
   * @desc 生成AI分析报告
   */
  getAiAnalyseReport(params: {
    scenario_key: string,
    report_type: string,
    title: string,
    analysis_scope: string,
    custom_prompt: string,
    target_risks_filter: any,
    generate_title: boolean,
    }) {
    return RiskManageSource.getAiAnalyseReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 查询AI报告任务结果
   */
  getAiAnalyseTaskReport(params: {
    task_id: string,
  }) {
    return RiskManageSource.getAiAnalyseTaskReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取AI报告详情
   */
  getAiAnalyseReportDetail(params: {
    report_id : string | number,
  }) {
    return RiskManageSource.getAiAnalyseReportDetail(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取历史报告列表
   */
  getHistoryReportList(params: {
    page: number,
    page_size: number,
    keyword?: string,
    title?: string,
    analysis_scope?: string,
    report_type?: string,
    status?: string,
    sort?: any,
  }) {
    return RiskManageSource.getHistoryReportList(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 重试AI分析报告
   */
  retryAiAnalyseReport(params: {
    report_id: string | number,
  }) {
    return RiskManageSource.retryAiAnalyseReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 编辑AI报告
   */
  updateAiAnalyseReport(params: {
    report_id: string | number,
    title: string,
    content?: string,
  }) {
    return RiskManageSource.updateAiAnalyseReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 导出AI报告
   */
  exportAiAnalyseReport(params: {
    report_id: string | number,
    export_format: string,
  }) {
    return RiskManageSource.exportAiAnalyseReport(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 报告关联风险列表
   */
  getReportRiskList(params: {
    report_id: string | number,
    page: number,
    page_size: number,
  }) {
    return RiskManageSource.getReportRiskList(params)
      .then(({ data }) => data);
  },
  /**
   * @desc 获取风险关联的场景
   */
  fetchRiskScenes(params: {
    end_time?: string,
    risk_view_type?: string,
    scope_id?: string,
    scope_type?: string,
    start_time?: string,
  }) {
    return RiskManageSource.getRiskScenes(params)
      .then(({ data }) => data);
  },
};
