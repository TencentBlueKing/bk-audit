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
export type NoticeMemberType = 'user' | 'role' | 'email';

export interface NoticeMember {
  type: NoticeMemberType;
  value: string;
}

export interface WecomGroupBinding {
  mode: 'bind' | 'create';
  chat_id: string;
  name?: string;
  bot_key?: string;
  use_default_bot_key?: boolean;
  last_error?: string;
}

export interface NoticeGroupReference {
  resource_type: string;
  resource_name: string;
  resource_id?: string | number;
}

export const NOTICE_ROLE_VALUES = ['责任人', '责任人上级', '场景管理员', '场景使用者', '系统管理员'];

export const BOT_KEY_MASK = '******';

export const NOTICE_TYPE_TO_API: Record<string, string> = {
  risk_handle: 'risk_process',
  risk_confirm: 'confirm',
  risk_remind: 'overdue',
  risk_upgrade: 'escalate',
  risk_close: 'close_misreport',
  package_fail: 'package_failed',
  converge: 'convergence',
};

export const NOTICE_TYPE_FROM_API: Record<string, string> = Object.fromEntries(
  Object.entries(NOTICE_TYPE_TO_API).map(([local, api]) => [api, local]),
);

export const NOTICE_CHANNEL_TO_API: Record<string, string> = {
  wecom: 'rtx',
  rtx: 'rtx',
  mail: 'mail',
  sms: 'sms',
  voice: 'voice',
};

export const NOTICE_CHANNEL_FROM_API: Record<string, string> = {
  rtx: 'wecom',
  wecom: 'wecom',
  mail: 'mail',
  sms: 'sms',
  voice: 'voice',
};

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export const isEmailMember = (value: string) => EMAIL_PATTERN.test(value.trim());

export const toNoticeMember = (
  item: string | NoticeMember,
  roleValues: string[] = NOTICE_ROLE_VALUES,
): NoticeMember => {
  if (item && typeof item === 'object') {
    return {
      type: item.type || 'user',
      value: `${item.value || ''}`.trim(),
    };
  }
  const value = `${item || ''}`.trim();
  if (isEmailMember(value)) {
    return { type: 'email', value };
  }
  if (roleValues.includes(value)) {
    return { type: 'role', value };
  }
  return { type: 'user', value };
};

export const noticeMemberValue = (item: string | NoticeMember) => (
  item && typeof item === 'object' ? `${item.value || ''}` : `${item || ''}`
);

export const noticeMemberValues = (list: Array<string | NoticeMember> = []) => (
  list.map(noticeMemberValue).filter(Boolean)
);
