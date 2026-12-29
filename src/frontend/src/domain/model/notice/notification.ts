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
import {
  NOTICE_CHANNEL_FROM_API,
  NOTICE_TYPE_FROM_API,
} from './notice-protocol';

export interface ConvergenceRulePayload {
  id?: number;
  name: string;
  event_types: string[];
  window_minutes: number;
  enabled: boolean;
}

export interface NotificationSettingsPayload {
  convergence_rules: ConvergenceRulePayload[];
  updated_by?: string;
  updated_at?: string;
}

export interface NotificationTemplatePayload {
  template_type: string;
  channel: string;
  title: string;
  body: string;
  source?: 'builtin' | 'platform';
  updated_by?: string;
  updated_at?: string | null;
}

export interface NotificationPreviewPayload {
  title: string;
  body: string;
  missing_variables?: string[];
  errors?: string[];
  sample_source?: 'risk' | 'system';
}

export interface NotificationTemplateVariablePayload {
  group: string;
  token: string;
  label: string;
  description?: string;
  sample?: string;
}

export default class NotificationSettingsModel {
  convergence_rules: ConvergenceRulePayload[];
  updated_by: string;
  updated_at: string;

  constructor(payload = {} as NotificationSettingsPayload) {
    this.convergence_rules = payload.convergence_rules || [];
    this.updated_by = payload.updated_by || '';
    this.updated_at = payload.updated_at || '';
  }
}

export const localNoticeType = (templateType: string) => (
  NOTICE_TYPE_FROM_API[templateType] || templateType
);

export const localNoticeChannel = (channel: string) => (
  NOTICE_CHANNEL_FROM_API[channel] || channel
);
