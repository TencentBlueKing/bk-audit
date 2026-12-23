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
import type ApplyDataModel from '@model/iam/apply-data';

import Request, {
  type IRequestPayload,
} from '@utils/request';

import ModuleBase from './module-base';

const PERMISSION_CHECK_CONCURRENCY = 4;
const permissionCheckQueue: Array<() => void> = [];
const permissionCheckInflight = new Map<string, Promise<unknown>>();
let permissionCheckActive = 0;

const permissionCheckKey = (params: { action_ids: string, resources?: string }) => (
  `${params.action_ids}::${params.resources ?? ''}`
);

const runPermissionCheck = <T>(task: () => Promise<T>) => new Promise<T>((resolve, reject) => {
  const start = () => {
    permissionCheckActive += 1;
    task()
      .then(resolve, reject)
      .finally(() => {
        permissionCheckActive -= 1;
        const next = permissionCheckQueue.shift();
        if (next) {
          next();
        }
      });
  };
  if (permissionCheckActive < PERMISSION_CHECK_CONCURRENCY) {
    start();
    return;
  }
  permissionCheckQueue.push(start);
});

class Iam extends ModuleBase {
  constructor() {
    super();
    this.module = '/api/v1/iam';
  }

  // 检查当前用户对该动作是否有权限
  check(params: { action_ids: string, resources?: string }, payload = {} as IRequestPayload) {
    const key = permissionCheckKey(params);
    const cached = permissionCheckInflight.get(key);
    if (cached) {
      return cached as ReturnType<typeof Request.get<Record<string, boolean>>>;
    }
    const request = runPermissionCheck(() => Request.get<Record<string, boolean>>(`${this.path}/permission/check/`, {
      params,
      payload,
    })).finally(() => {
      permissionCheckInflight.delete(key);
    });
    permissionCheckInflight.set(key, request);
    return request;
  }
  // 检查当前用户是否拥有任意权限策略
  checkAny(params: { action_ids: string }) {
    return Request.get<Record<string, boolean>>(`${this.path}/permission/check_any/`, {
      params,
    });
  }
  // 获取权限申请数据
  getApplyData(params: { action_ids: string, resources?: string}) {
    return Request.get<ApplyDataModel>(`${this.path}/permission/apply_data/`, {
      params,
    });
  }
}

export default new Iam();
