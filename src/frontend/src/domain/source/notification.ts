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
import type {
  NotificationPreviewPayload,
  NotificationSettingsPayload,
  NotificationTemplatePayload,
  NotificationTemplateVariablePayload,
} from '@model/notice/notification';

import Request from '@utils/request';

import ModuleBase from './module-base';

class Notification extends ModuleBase {
  constructor() {
    super();
    this.module = '/api/v1/platform';
  }

  getSettings() {
    return Request.get<NotificationSettingsPayload>(`${this.module}/notification-settings/`);
  }

  saveSettings(params: { convergence_rules: NotificationSettingsPayload['convergence_rules'] }) {
    return Request.put<NotificationSettingsPayload>(`${this.module}/notification-settings/`, {
      params,
    });
  }

  getTemplates(params?: { template_type?: string; channel?: string }) {
    return Request.get<NotificationTemplatePayload[]>(`${this.module}/notification-templates/`, {
      params,
    });
  }

  getTemplateVariables(params?: {
    template_type?: string;
    strategy_id?: string | number;
    scene_id?: string | number;
    event_fields?: string;
    risk_id?: string;
  }) {
    return Request.get<NotificationTemplateVariablePayload[]>(
      `${this.module}/notification-template-variables/`,
      { params },
    );
  }

  saveTemplate(params: {
    template_type: string;
    channel: string;
    title?: string;
    body: string;
  }) {
    const { template_type: templateType, channel, ...rest } = params;
    return Request.patch<NotificationTemplatePayload>(
      `${this.module}/notification-templates/${templateType}/${channel}/`,
      { params: rest, payload: { catchError: true } },
    );
  }

  restoreTemplate(params: { template_type: string; channel: string }) {
    return Request.delete<NotificationTemplatePayload>(
      `${this.module}/notification-templates/${params.template_type}/${params.channel}/`,
    );
  }

  previewTemplate(params: {
    template_type: string;
    channel: string;
    title?: string;
    body?: string;
    sample_type?: 'default' | 'risk' | 'convergence';
    risk_id?: string;
    strategy_id?: string | number;
    event_fields?: string[];
  }) {
    const { template_type: templateType, channel, ...rest } = params;
    return Request.post<NotificationPreviewPayload>(
      `${this.module}/notification-templates/${templateType}/${channel}/preview/`,
      { params: rest, payload: { catchError: true } },
    );
  }

  getPreviewRisks(params: {
    page_size: number;
    strategy_id?: string;
    risk_id?: string;
    title?: string;
  }) {
    const { page_size: pageSize, ...rest } = params;
    return Request.post<{
      total: number;
      results: Array<{ risk_id: string; title: string; risk_level: string; status: string }>;
    }>(`/api/v1/risks/?page=1&page_size=${pageSize}`, {
      params: { ...rest, sort: ['-event_time', '-risk_id'] },
      payload: { catchError: true },
    });
  }

  testSend(params: {
    template_type: string;
    channel: string;
    title?: string;
    body?: string;
    receivers?: Array<{ type: string; value: string }>;
    wecom_groups?: Array<{ chat_id: string; bot_key?: string }>;
    sample_type?: 'default' | 'risk' | 'convergence';
    risk_id?: string;
    strategy_id?: string | number;
    event_fields?: string[];
  }) {
    const { template_type: templateType, channel, ...rest } = params;
    return Request.post<{ success: boolean; message: string; delivery_id?: number }>(
      `${this.module}/notification-templates/${templateType}/${channel}/test-send/`,
      { params: rest },
    );
  }
}

export default new Notification();
