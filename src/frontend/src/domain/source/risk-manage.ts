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
import type RiskManageModel from '@model/risk/risk';
import type StrategyInfo from '@model/risk/strategy-info';

import Request, {
  type IRequestResponsePaginationData,
} from '@utils/request';

import ModuleBase from './module-base';

import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

class RiskManage extends ModuleBase {
  api: string;
  constructor() {
    super();
    this.module = '/api/v1/risks';
    this.api = '/api/v1';
  }
  // 获取风险列表
  getRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return Request.post<IRequestResponsePaginationData<RiskManageModel>>(`${this.module}/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 获取正在生成的事件列表
  getAddEventList(params: {
    id: string
  }) {
    return Request.get(`${this.module}/${params.id}/`, {
      params,
    });
  }
  // 编辑风险标题
  updateRiskTitle(params: {
    risk_id: string | number,
    title: string
  }) {
    return Request.put(`${this.module}/${params.risk_id}/`, {
      params,
    });
  }
  // 获取待我处理的风险列表
  getTodoRiskList(params: {
      page: number,
      page_size: number,
      scene_id?: string,
    }) {
    return Request.post<IRequestResponsePaginationData<RiskManageModel>>(`${this.module}/todo/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 我关注的获取风险列表
  getWatchRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return Request.post<IRequestResponsePaginationData<RiskManageModel>>(`${this.module}/watch/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 获取处理历史风险列表
  getProcessedRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return Request.post<IRequestResponsePaginationData<RiskManageModel>>(`${this.module}/processed/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 获取待我确认的风险列表
  getConfirmRiskList(params: {
    page: number,
    page_size: number,
    scene_id?: string,
  }) {
    return Request.post<IRequestResponsePaginationData<RiskManageModel>>(`${this.module}/pending_confirm/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 获取风险可用字段
  getFields() {
    return Request.get<Array<{
      id: string,
      name: string,
    }>>(`${this.module}/fields/`);
  }

  // 获取风险事件可用字段
  getEventFields(params: Record<string, any>) {
    if (!('strategy_ids' in params)) {
      return Request.get(`${this.module}/event_fields/`, {
        params,
      });
    }
    // 将数组转为URL查询字符串格式
    const urlParams = new URLSearchParams();
    params?.strategy_ids.forEach((id: string | number) => {
      urlParams.append('strategy_ids', id.toString());
    });
    return Request.get(`${this.module}/event_fields/?${urlParams.toString()}`, {
    });
  }
  // 获取风险状态类型
  getRiskStatusCommon() {
    return Request.get<Array<{
      id: string,
      name: string,
    }>>(`${this.module}/status_common/`);
  }
  // 获取风险标签
  getRiskTags(params: Record<string, any>) {
    const sceneParams = getSceneSystemParams();
    const { noNeedSceneParams, ...restParams } = params;  // 解构分离不需要的参数
    const requestParams = noNeedSceneParams
      ? { ...restParams }
      : {
        ...restParams,
        scope_id: params.scope_id  ?? sceneParams.scope_id,
        scope_type: params.scope_type  ?? sceneParams.scope_type,
      };
    return Request.get<Array<{
      id: string,
      name: string,
      scope_id?: string | number,
      scope_type?: string
    }>>(`${this.module}/tags/`, {
      params: requestParams,
    });
  }
  // 获取风险详情
  getRiskById(params: {
    id: string,
  }) {
    return Request.get<RiskManageModel>(`${this.module}/${params.id}/`, {
      params,
    });
  }
  // 获取风险策略信息
  getRiskInfo(params: {
    id: string,
  }) {
    return Request.get<StrategyInfo>(`${this.module}/${params.id}/strategy_info/`);
  }
  // 人工执行处理套餐
  autoProcess(params: {
    risk_id: string
  }) {
    return Request.post(`${this.module}/${params.risk_id}/auto_process/`, {
      params,
    });
  }

  // 人工关单
  close(params: {
    risk_id: string,
    description: string
  }) {
    return Request.post(`${this.module}/${params.risk_id}/close/`, {
      params,
    });
  }

  // 强制终止处理套餐
  forceRevokeAutoProcess(params: {
    risk_id: string
  }) {
    return Request.post(`${this.module}/${params.risk_id}/force_revoke_auto_process/`, {
      params,
    });
  }
  // 重开单据
  reopen(params: {
    risk_id: string,
    new_operators: string[]
  }) {
    return Request.post(`${this.module}/${params.risk_id}/reopen/`, {
      params,
    });
  }

  // 重试处理套餐
  retryAutoProcess(params: {
    node_id: string,
    risk_id: string
  }) {
    return Request.post(`${this.module}/${params.risk_id}/retry_auto_process/`, {
      params,
    });
  }


  // 更新风险标记 / 标记误报
  updateRiskLabel(params: {
    risk_id: string,
    risk_label: string,
    [key: string]: any,
  }) {
    return Request.put(`${this.module}/${params.risk_id}/risk_label/`, {
      params,
    });
  }

  // 人工转单
  transRisk(params: {
    risk_id: string,
    new_operators: string[],
    description: string
  }) {
    return Request.post(`${this.module}/${params.risk_id}/trans/`, {
      params,
    });
  }
  // 批量转单
  batchTransRisk(params: {
    risk_ids: string[],
    new_operators: Array<string | { type: 'user' | 'field', value: string }>,
    description: string
  }) {
    return Request.post(`${this.module}/bulk_trans/`, {
      params,
    });
  }
  // 批量处理能力检查
  previewBatchActions(params: {
    risk_ids: string[],
  }) {
    return Request.post(`${this.module}/batch_actions/preview/`, {
      params,
    });
  }
  // 手动发送 BKSEC 工单（单条/批量共用）
  bksecDispatch(params: {
    risk_ids: string[],
  }) {
    return Request.post(`${this.module}/bksec_dispatch/`, {
      params,
      payload: { catchError: true },
    });
  }
  // 批量人工关单
  bulkCloseRisk(params: {
    risk_ids: string[],
    description: string,
  }) {
    return Request.post(`${this.module}/bulk_close/`, {
      params,
    });
  }
  // 批量处理套餐
  bulkAutoProcessRisk(params: {
    risk_ids: string[],
    pa_id: number,
    pa_params: Record<string, any>,
    auto_close_risk: boolean,
  }) {
    return Request.post(`${this.module}/bulk_auto_process/`, {
      params,
    });
  }
  // 批量标记误报
  bulkMisreportRisk(params: {
    risk_ids: string[],
    description: string,
    [key: string]: any,
  }) {
    return Request.post(`${this.module}/bulk_misreport/`, {
      params,
    });
  }
  // 批量解除误报
  bulkUnmisreportRisk(params: {
    risk_ids: string[],
    new_operators: Array<{ type: 'user', value: string }>,
  }) {
    return Request.post(`${this.module}/bulk_unmisreport/`, {
      params,
    });
  }
  // 确认风险
  confirmRisk(params: {
    risk_id: string | number,
    description?: string,
  }) {
    return Request.post(`${this.module}/${params.risk_id}/confirm/`, {
      params: {
        description: params.description,
      },
    });
  }
  // 确认为误报（可带 whitelist，仅 false_positive）
  confirmAsMisreport(params: {
    risk_id: string | number,
    description?: string,
    [key: string]: any,
  }) {
    return Request.post(`${this.module}/${params.risk_id}/confirm_as_misreport/`, {
      params,
    });
  }
  // 批量确认风险单
  batchConfirmRisk(params: {
    risk_ids: string[],
    description?: string,
  }) {
    return Request.post(`${this.module}/batch_confirm/`, {
      params,
    });
  }
  // 批量确认为误报（可带 whitelist，仅 false_positive）
  batchConfirmAsMisreport(params: {
    risk_ids: string[],
    description?: string,
    [key: string]: any,
  }) {
    return Request.post(`${this.module}/batch_confirm_as_misreport/`, {
      params,
    });
  }
  // 批量导出
  batchExport(params: {
    risk_view_type: string,
    risk_ids?: string[],
    filters?: Record<string, any>,
  }) {
    return Request.post(`${this.module}/export/`, {
      params,
      responseType: 'blob',
    });
  }
  // 异步批量导出
  batchAsyncExport(params: {
    risk_view_type: string,
    risk_ids?: string[],
    filters?: Record<string, any>,
  }) {
    return Request.post(`${this.module}/export/async/`, {
      params,
    });
  }
  addEvent(params: Record<string, any>) {
    return Request.post(`${this.api}/events/`, {
      params,
    });
  }
  getReportRiskVar(params:  Record<string, any>) {
    return Request.get(`${this.path}/report/risk_variables/`, {
      params,
    });
  }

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
    return Request.post(`${this.path}/report/preview/`, {
      params,
    });
  }


  getAiPreview(params: {
    id: string,
    risk_id: string,
    ai_variables: Array<{
      name: string,
      prompt_template: string
    }>
  }) {
    return Request.post(`${this.api}/risk_report/${params.id}/ai_preview/`, {
      params,
    });
  }
  getTaskRiskReport(params: {
    task_id: string,
  }) {
    return Request.get(`${this.api}/risk_report/task/`, {
      params,
    });
  }

  // 自然语言转风险筛选条件（nl2risk_filter）
  nl2RiskFilter(params: {
    query: string,
    tags?: Array<{ id: number; name: string }>,
    strategies?: Array<{ id: number; name: string }>,
    scenes?: Array<{ id: number; name: string }>,
    scope_type?: string,
    scope_id?: string,
    risk_view_type?: string,
  }) {
    return Request.post<{
      filter_conditions: Record<string, any>,
      message: string,
    }>(`${this.module}/nl2risk_filter/`, {
      params,
    });
  }
  // 获取搜索历史
  getNl2RiskFilterLog(params: {
    end_time?: string,
    page: number,
    page_size: number,
    risk_view_type?: string,
    start_time?: string,
    status?: string,
  }) {
    const query = new URLSearchParams();
    Object.entries(params || {}).forEach(([key, value]) => {
      if (value === undefined || value === null || value === '') {
        return;
      }
      query.append(key, String(value));
    });
    const qs = query.toString();
    return Request.get<IRequestResponsePaginationData<{
      id: number,
      query: string,
      response_data: string,
      status: string,
    }>>(`${this.module}/nl2risk_filter_log/${qs ? `?${qs}` : ''}`);
  }
  getAiAnalyseList() {
    return Request.get(`${this.api}/analyse_report/scenarios/`);
  }
  // 生成AI分析报告
  getAiAnalyseReport(params: {
    scenario_key: string,
    report_type: string,
    title: string,
    analysis_scope: string,
    custom_prompt: string,
    target_risks_filter: any,
    generate_title: boolean,
    }) {
    return Request.post(`${this.api}/analyse_report/generate/`, {
      params,
    });
  }
  // 查询AI报告任务结果
  getAiAnalyseTaskReport(params: {
    task_id: string,
  }) {
    return Request.get(`${this.api}/analyse_report/task/`, {
      params,
    });
  }
  // 获取AI报告详情
  getAiAnalyseReportDetail(params: {
    report_id: string | number,
  }) {
    return Request.get(`${this.api}/analyse_report/${params.report_id}/`, {
      params,
    });
  }
  // 重试AI分析报告
  retryAiAnalyseReport(params: {
    report_id: string | number,
  }) {
    return Request.post(`${this.api}/analyse_report/${params.report_id}/retry/`, {
      params: {
        report_id: params.report_id,
      },
    });
  }
  // 获取历史报告列表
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
    return Request.post(`${this.api}/analyse_report/?page=${params.page}&page_size=${params.page_size}`, {
      params,
    });
  }
  // 编辑AI报告
  updateAiAnalyseReport(params: {
    report_id: string | number,
    title: string,
    content?: string,
  }) {
    return Request.put(`${this.api}/analyse_report/${params.report_id}/`, {
      params,
    });
  }
  // 导出AI报告
  exportAiAnalyseReport(params: {
    report_id: string | number,
    export_format: string,
  }) {
    return Request.get(`${this.api}/analyse_report/${params.report_id}/export/`, {
      params,
      responseType: 'blob',
    });
  }
  // 报告关联风险列表
  getReportRiskList(params: {
    report_id: string | number,
    page: number,
    page_size: number,
  }) {
    return Request.get(`${this.api}/analyse_report/${params.report_id}/risks/`, {
      params,
    });
  }
  // 获取风险关联的场景
  getRiskScenes(params: {
    end_time?: string,
    risk_view_type?: string,
    scope_id?: string,
    scope_type?: string,
    start_time?: string,
  }) {
    return Request.get(`${this.module}/scenes/`, {
      params,
    });
  }
}
export default new RiskManage();
