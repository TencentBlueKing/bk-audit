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
import { cloneDeep, isEqual } from 'lodash';
import { computed, shallowRef } from 'vue';

import type { ResponseConfig } from '@views/tools/api-tool/ui-extension';

interface DebugConfig {
  api: { headers: Array<{ key: string; value: string }> };
  params: Array<Record<string, unknown>>;
  response: ResponseConfig;
}

// 沿用参数表的重调规则。显示名、说明、默认值和表单临时校验状态不参与结构比较。
const snapshotOf = ({ api, params, response }: DebugConfig) => ({
  api: { ...api, headers: (api.headers || []).map(({ key, value }) => ({ key, value })) },
  params: params.map(field => ({
    name: field.raw_name,
    type: field.field_category,
    position: field.position,
    required: String(field.required),
    visible: String(field.is_show),
    binding: field.selector_binding || {},
    split: field.split_config,
  })),
  response: response.mode === 'async' ? response : { mode: response.mode },
});

interface DebugRecord {
  snapshot: ReturnType<typeof snapshotOf>;
  status: 'processing' | 'success' | 'failed';
  executionId: string;
}

// 每个编辑组件实例独立持有，历史列表和试发请求不参与这里的状态转换。
export default function useExecutionSession(readConfig: () => DebugConfig) {
  const record = shallowRef<DebugRecord>();
  const capture = () => cloneDeep(snapshotOf(readConfig()));
  const changed = computed(() => !!record.value && !isEqual(record.value.snapshot, snapshotOf(readConfig())));
  const processing = computed(() => record.value?.status === 'processing');
  const done = computed(() => !!record.value && !processing.value && !changed.value);
  const success = computed(() => done.value && record.value?.status === 'success');
  const executionId = computed(() => (success.value ? record.value?.executionId || '' : ''));

  const restore = (hasResult: boolean, id = '') => {
    record.value = hasResult ? { snapshot: capture(), status: 'success', executionId: id } : undefined;
  };
  const start = () => {
    record.value = { snapshot: capture(), status: 'processing', executionId: '' };
  };
  const finish = (ok: boolean, id: string) => {
    if (record.value?.status !== 'processing') return;
    record.value = { ...record.value, status: ok ? 'success' : 'failed', executionId: ok ? id : '' };
  };
  return { changed, processing, done, success, executionId, restore, start, finish };
}
