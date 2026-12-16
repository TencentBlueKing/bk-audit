<!--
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
  See the License for the specific language governing permissions and limitations under the License.
-->
<template>
  <div
    class="game-linked-select">
    <bk-select
      :disabled="disabled || gate.disabled"
      filterable
      :loading="loading"
      :model-value="selectValue"
      :no-data-text="emptyText"
      :placeholder="gate.disabled ? gate.tip : placeholder"
      @change="onSelect">
      <bk-option
        v-for="item in shownOptions"
        :id="item.id"
        :key="item.id"
        :name="item.name" />
      <template #empty>
        <div class="game-linked-empty">
          {{ emptyText }}
        </div>
      </template>
    </bk-select>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';

  import ToolManageService from '@service/tool-manage';

  import { getConcreteSceneId, getSceneSystemParams } from '@utils/assist/scene-system-params';

  import { useToolManageContext } from '@views/tool-manage-shared/context';

  import {
    accountGate,
    accountQueryBindings,
    businessGate,
    candidateParams,
    emptyCandidateText,
    type LinkParam,
    personCount,
  } from '../selector-link';

  const props = withDefaults(defineProps<{
    modelValue: string | number | null;
    fieldCategory: string;
    binding?: LinkParam['selector_binding'];
    peers: LinkParam[];
    selfKey: string;
    options?: Array<{ id: string | number; name: string; raw?: unknown }>;
    disabled?: boolean;
    checkDependency?: boolean;
    placeholder?: string;
    toolUid?: string;
    locate?: 'tool' | 'draft';
  }>(), {
    binding: () => ({}),
    options: () => [],
    disabled: false,
    checkDependency: true,
    placeholder: '请选择',
    toolUid: '',
    locate: 'draft',
  });

  const emit = defineEmits<{(e: 'update:modelValue', value: unknown): void }>();
  const toolManageScope = useToolManageContext().scope;

  const current = computed<LinkParam>(() => ({
    raw_name: props.selfKey,
    field_category: props.fieldCategory,
    selector_binding: props.binding,
    value: props.modelValue,
  }));

  const loadedOptions = ref<Array<{ id: string | number; name: string; raw?: unknown }>>([]);
  const loading = ref(false);
  let requestTicket = 0;

  const gate = computed(() => {
    if (!props.checkDependency) return { disabled: false, tip: '' };
    const linked = props.fieldCategory === 'game_account'
      ? accountGate(current.value, props.peers)
      : businessGate(current.value, props.peers);
    if (linked.disabled) return linked;
    const { missing } = candidateParams(current.value, props.peers);
    if (missing) {
      const emptyPerson = Object.values(accountQueryBindings(current.value, props.peers)).some((rawName) => {
        const peer = props.peers.find(item => (item.raw_name || item.var_name) === rawName);
        if (peer?.field_category === 'person_select') return true;
        return peer?.field_category === 'single_person_select' && personCount(peer.value ?? peer.default_value) !== 1;
      });
      const multiPerson = Object.values(accountQueryBindings(current.value, props.peers)).some((rawName) => {
        const peer = props.peers.find(item => (item.raw_name || item.var_name) === rawName);
        return peer?.field_category === 'person_select';
      });
      return { disabled: true, tip: multiPerson ? '不支持多选人员选择器' : (emptyPerson ? '请先选择人员' : '请先完成依赖项') };
    }
    return linked;
  });

  const shownOptions = computed(() => {
    const source = props.locate === 'tool' || props.binding?.data_source_uid
      ? loadedOptions.value
      : props.options;
    return source.map(item => ({
      id: String(item.id),
      name: item.name,
      raw: Object.prototype.hasOwnProperty.call(item, 'raw') ? item.raw : item.id,
    }));
  });
  const onSelect = (value: string | number | null) => {
    if (value === '' || value == null) {
      emit('update:modelValue', null);
      return;
    }
    const found = shownOptions.value.find(item => item.id === String(value));
    emit('update:modelValue', found ? found.raw as string | number | null : value);
  };
  const selectValue = computed(() => {
    const value = props.modelValue;
    if (value === null || value === undefined || value === '') return null;
    return String(value);
  });

  const loadCandidates = async () => {
    const sourceUid = props.binding?.data_source_uid || '';
    const canQuery = (props.locate === 'tool' && props.toolUid) || sourceUid;
    const ticket = requestTicket + 1;
    requestTicket = ticket;
    if (!canQuery || gate.value.disabled) {
      loadedOptions.value = [];
      loading.value = false;
      return;
    }
    const { params, missing } = candidateParams(current.value, props.peers);
    if (missing) {
      loadedOptions.value = [];
      loading.value = false;
      return;
    }
    const scope = getSceneSystemParams();
    const sceneId = toolManageScope === 'scene' ? getConcreteSceneId() : undefined;
    const draftPayload = {
      ...(sceneId ? { scene_id: sceneId } : {}),
      params,
    };
    const toolPayload = {
      scope_type: scope.scope_type,
      ...(scope.scope_id ? { scope_id: scope.scope_id } : {}),
      params,
    };
    loading.value = true;
    try {
      const data = props.locate === 'tool' && props.toolUid
        ? await ToolManageService.queryDataSource({
          uid: props.toolUid,
          raw_name: props.selfKey,
          ...toolPayload,
        })
        : await ToolManageService.queryDataSource({
          data_source_uid: sourceUid,
          ...draftPayload,
        });
      if (ticket !== requestTicket) return;
      loadedOptions.value = (data?.items || []).map(item => ({
        id: String(item.value),
        name: item.label,
        raw: item.value,
      }));
    } catch {
      if (ticket === requestTicket) loadedOptions.value = [];
    } finally {
      if (ticket === requestTicket) loading.value = false;
    }
  };

  watch(() => gate.value.disabled, (disabled) => {
    if (!disabled) return;
    if (props.modelValue === null || props.modelValue === undefined || props.modelValue === '') return;
    emit('update:modelValue', null);
  });

  // 参数名、显示名每次按键都会换一批 peers 对象。只比较真正发给候选查询的内容。
  const querySignature = computed(() => {
    const { params, missing } = candidateParams(current.value, props.peers);
    return JSON.stringify({
      uid: props.locate === 'tool' ? props.toolUid : (props.binding?.data_source_uid || ''),
      locate: props.locate,
      raw: props.selfKey,
      disabled: gate.value.disabled,
      missing,
      params,
    });
  });

  watch(querySignature, () => {
    loadCandidates();
  }, { immediate: true });

  const emptyText = computed(() => {
    if (props.fieldCategory !== 'game_account') return emptyCandidateText(current.value);
    const source = props.peers.find(item => (item.raw_name || item.var_name) === props.binding?.source_raw_name);
    if (source?.selector_binding?.mode === 'by_person') return '暂无该人员在所选游戏业务下的账号';
    return '暂无该游戏业务下的账号';
  });
</script>
<style lang="postcss" scoped>
  .game-linked-select {
    width: 100%;
    height: 100%;
  }

  .game-linked-select :deep(.bk-select),
  .game-linked-select :deep(.bk-select-trigger) {
    width: 100%;
    height: 100%;
    border-radius: 0;
  }

  .game-linked-empty {
    padding: 8px 12px;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }
</style>
