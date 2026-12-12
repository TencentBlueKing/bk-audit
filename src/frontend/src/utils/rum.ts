/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and
  limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
*/

import type { Router } from 'vue-router';

import type ConfigModel from '@model/root/config';

import { BkRumWeb } from '@blueking/rum-web';
import { vueRouterSource } from '@blueking/rum-web/vue-router';

/** 热更新会重新执行入口，实例挂在 globalThis 上，避免再次 patch fetch/xhr。 */
const RUM_SINGLETON_KEY = '__BK_AUDIT_RUM__';

type RumHost = typeof globalThis & {
  [RUM_SINGLETON_KEY]?: BkRumWeb;
};

export type RumStartup = {
  application: {
    name: string;
    environment?: string;
    version?: string;
  };
  transport: {
    endpoint: string;
    token: string;
  };
};

const nonempty = (value?: string) => {
  const text = value?.trim();
  return text || undefined;
};

/**
 * 从首页 data.rum 取出启动参数。
 * 开关关闭或 name / endpoint / token 不全时不启动。
 * endpoint 是 Collector 根地址，不要带 /v1/rum。
 */
export const readRumStartup = (rum?: ConfigModel['rum']): RumStartup | undefined => {
  if (!rum?.enabled) return undefined;
  const name = nonempty(rum.application?.name);
  const endpoint = nonempty(rum.transport?.endpoint);
  const token = nonempty(rum.transport?.token);
  if (!name || !endpoint || !token) return undefined;
  return {
    application: {
      name,
      environment: nonempty(rum.application?.environment),
      version: nonempty(rum.application?.version),
    },
    transport: {
      endpoint,
      token,
    },
  };
};

/** 给 BK_AUDIT_CONFIG 用的副本，不含上报 token。 */
export const configWithoutRumToken = (config: ConfigModel) => {
  const stored = JSON.parse(JSON.stringify(config)) as ConfigModel;
  if (stored.rum?.transport) {
    delete stored.rum.transport.token;
  }
  return stored;
};

/**
 * 全页只创建一个 BkRumWeb。
 */
export const initRum = (router: Router, startup: RumStartup, userId?: string): BkRumWeb => {
  const host = globalThis as RumHost;
  const existing = host[RUM_SINGLETON_KEY];
  const id = nonempty(userId);
  if (existing) {
    if (id) existing.setUser({ id });
    return existing;
  }

  const rum = new BkRumWeb({
    application: startup.application,
    transport: startup.transport,
    context: id ? { user: { id } } : undefined,
    tracking: {
      view: { source: vueRouterSource(router) },
      blankScreen: { rootSelector: '#app' },
    },
  });

  host[RUM_SINGLETON_KEY] = rum;
  return rum;
};
