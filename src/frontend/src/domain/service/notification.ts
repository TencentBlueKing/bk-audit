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
import NotificationSettingsModel, {
  localNoticeChannel,
  localNoticeType,
  type NotificationTemplatePayload,
} from '@model/notice/notification';
import {
  NOTICE_CHANNEL_TO_API,
  NOTICE_TYPE_TO_API,
} from '@model/notice/notice-protocol';

import NotificationSource from '../source/notification';

export default {
  fetchSettings() {
    return NotificationSource.getSettings()
      .then(({ data }) => new NotificationSettingsModel(data));
  },
  saveSettings(params: { convergence_rules: NotificationSettingsModel['convergence_rules'] }) {
    return NotificationSource.saveSettings(params)
      .then(({ data }) => new NotificationSettingsModel(data));
  },
  fetchTemplateVariables(params: {
    noticeType: string;
    strategyId?: string | number;
    sceneId?: string | number;
    eventFields?: string[];
    riskId?: string;
  }) {
    if (!params?.noticeType) {
      return Promise.resolve([]);
    }
    const query: {
      template_type: string;
      strategy_id?: string | number;
      scene_id?: string | number;
      event_fields?: string;
      risk_id?: string;
    } = {
      template_type: NOTICE_TYPE_TO_API[params.noticeType] || params.noticeType,
    };
    if (params.strategyId) {
      query.strategy_id = params.strategyId;
    }
    if (params.sceneId) {
      query.scene_id = params.sceneId;
    }
    if (params.eventFields?.length) {
      query.event_fields = params.eventFields.join(',');
    }
    if (params.riskId) {
      query.risk_id = params.riskId;
    }
    return NotificationSource.getTemplateVariables(query)
      .then(({ data }) => data || []);
  },
  fetchTemplates(params?: { template_type?: string; channel?: string }) {
    const query = params
      ? {
        template_type: params.template_type
          ? (NOTICE_TYPE_TO_API[params.template_type] || params.template_type)
          : undefined,
        channel: params.channel
          ? (NOTICE_CHANNEL_TO_API[params.channel] || params.channel)
          : undefined,
      }
      : undefined;
    return NotificationSource.getTemplates(query)
      .then(({ data }) => (data || []).map(item => ({
        ...item,
        local_type: localNoticeType(item.template_type),
        local_channel: localNoticeChannel(item.channel),
      })));
  },
  saveTemplate(params: {
    noticeType: string;
    channel: string;
    title?: string;
    body: string;
  }) {
    return NotificationSource.saveTemplate({
      template_type: NOTICE_TYPE_TO_API[params.noticeType] || params.noticeType,
      channel: NOTICE_CHANNEL_TO_API[params.channel] || params.channel,
      title: params.title,
      body: params.body,
    }).then(({ data }) => data as NotificationTemplatePayload);
  },
  restoreTemplate(params: { noticeType: string; channel: string }) {
    return NotificationSource.restoreTemplate({
      template_type: NOTICE_TYPE_TO_API[params.noticeType] || params.noticeType,
      channel: NOTICE_CHANNEL_TO_API[params.channel] || params.channel,
    }).then(({ data }) => data as NotificationTemplatePayload);
  },
  previewTemplate(params: {
    noticeType: string;
    channel: string;
    title?: string;
    body?: string;
    sample_type?: 'default' | 'risk' | 'convergence';
    risk_id?: string;
    strategy_id?: string | number;
    event_fields?: string[];
  }) {
    return NotificationSource.previewTemplate({
      template_type: NOTICE_TYPE_TO_API[params.noticeType] || params.noticeType,
      channel: NOTICE_CHANNEL_TO_API[params.channel] || params.channel,
      title: params.title,
      body: params.body,
      sample_type: params.sample_type,
      risk_id: params.risk_id,
      strategy_id: params.strategy_id,
      event_fields: params.event_fields,
    }).then(({ data }) => data);
  },
  fetchPreviewRisks(params: { pageSize: number; strategyId?: string | number; keyword?: string }) {
    const keyword = params.keyword?.trim() || '';
    const query: { page_size: number; strategy_id?: string; risk_id?: string; title?: string } = {
      page_size: params.pageSize,
    };
    if (params.strategyId) {
      query.strategy_id = String(params.strategyId);
    }
    if (/^\d+$/.test(keyword)) {
      query.risk_id = keyword;
    } else if (keyword) {
      query.title = keyword;
    }
    return NotificationSource.getPreviewRisks(query)
      .then(({ data }) => ({
        total: data?.total || 0,
        results: (data?.results || []).map(item => ({
          id: String(item.risk_id),
          title: item.title || '',
          level: item.risk_level || '',
          status: item.status || '',
        })),
      }));
  },
  testSend(params: {
    noticeType: string;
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
    const payload: {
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
    } = {
      template_type: NOTICE_TYPE_TO_API[params.noticeType] || params.noticeType,
      channel: params.channel === 'wecom_group'
        ? 'wecom_group'
        : (NOTICE_CHANNEL_TO_API[params.channel] || params.channel),
      title: params.title,
      body: params.body,
      sample_type: params.sample_type,
      risk_id: params.risk_id,
      strategy_id: params.strategy_id,
      event_fields: params.event_fields,
    };
    if (params.wecom_groups?.length) {
      payload.wecom_groups = params.wecom_groups;
    } else {
      payload.receivers = params.receivers;
    }
    return NotificationSource.testSend(payload).then(({ data }) => data);
  },
};
