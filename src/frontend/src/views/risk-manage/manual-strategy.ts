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

export const toManualStrategyOption = (item: { label: string; value: number; status?: string }) => ({
  strategy_id: item.value,
  strategy_name: item.label,
  status: item.status,
});

export const getAddEventDisabledReason = (status?: string) => {
  if (!status) {
    return '未获取到策略状态，暂不支持新增关联事件';
  }
  if (status === 'disabled') {
    return '该策略已停用，暂不支持新增关联事件';
  }
  if (status === 'draft') {
    return '该策略为草稿，暂不支持新增关联事件';
  }
  return '';
};
