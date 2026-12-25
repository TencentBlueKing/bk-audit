<!--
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
-->
<template>
  <bk-dialog
    :is-show="isShow"
    :quick-close="false"
    :title="title"
    :width="680"
    @closed="close"
    @confirm="confirm">
    <div class="field-path-dialog">
      <div class="field-path-json">
        <div class="field-path-head">
          <span>响应 JSON</span>
          <button
            class="field-path-call-toggle"
            type="button"
            @click="callOpen = !callOpen">
            {{ callLabel }}
            <audit-icon :type="callOpen ? 'angle-double-up' : 'angle-double-down'" />
          </button>
        </div>
        <div
          v-if="callOpen"
          class="field-path-call">
          <div class="field-path-url">
            <span class="field-path-method">{{ method || 'GET' }}</span>
            <span>{{ url || '未填写接口 URL' }}</span>
          </div>
          <div class="field-path-tip">
            <audit-icon
              class="field-path-tip-icon"
              type="tishi" />
            <span>{{ callTip }}</span>
          </div>
          <template v-if="callMode === 'poll'">
            <div class="field-path-poll">
              <div
                class="field-path-param"
                :class="{ 'is-error': fieldErrors.taskId }">
                <div class="field-path-label">
                  任务 ID
                  <span class="is-required">*</span>
                </div>
                <bk-input
                  v-model="taskId"
                  :disabled="sending"
                  placeholder="请输入任务ID" />
                <div
                  v-if="fieldErrors.taskId"
                  class="field-path-error">
                  {{ fieldErrors.taskId }}
                </div>
              </div>
              <bk-button
                class="field-path-send"
                :loading="sending"
                outline
                theme="primary"
                @click="send">
                发送请求
              </bk-button>
            </div>
          </template>
          <template v-else>
            <div
              v-if="callParams.length"
              class="field-path-grid">
              <div
                v-for="item in callParams"
                :key="item.key"
                class="field-path-param"
                :class="{ 'is-error': fieldErrors[item.key], 'is-range': isTimeRange(item.fieldCategory) }">
                <div class="field-path-label">
                  {{ item.label }}
                  <span
                    v-if="item.required"
                    class="is-required">*</span>
                </div>
                <audit-user-selector-tenant
                  v-if="item.fieldCategory === 'person_select' || item.fieldCategory === 'single_person_select'"
                  v-model="callValues[item.key]"
                  allow-create
                  :is-disabled="sending"
                  :multiple="item.fieldCategory !== 'single_person_select'"
                  placeholder="请选择人员" />
                <game-linked-select
                  v-else-if="item.fieldCategory === 'game_business' || item.fieldCategory === 'game_account'"
                  v-model="callValues[item.key]"
                  :binding="item.binding"
                  :disabled="sending"
                  :field-category="item.fieldCategory"
                  :peers="peerParams"
                  :placeholder="item.placeholder"
                  :self-key="item.key" />
                <tool-time-range-picker
                  v-else-if="isTimeRange(item.fieldCategory)"
                  v-model="callValues[item.key]"
                  class="field-path-control"
                  :disabled="sending"
                  :placeholder="item.placeholder" />
                <bk-date-picker
                  v-else-if="isTimePoint(item.fieldCategory)"
                  v-model="callValues[item.key]"
                  append-to-body
                  class="field-path-control"
                  clearable
                  :disabled="sending"
                  type="datetime" />
                <bk-input
                  v-else-if="item.fieldCategory === 'number_input'"
                  v-model="callValues[item.key]"
                  :disabled="sending"
                  :placeholder="item.placeholder"
                  type="number" />
                <bk-input
                  v-else
                  v-model="callValues[item.key]"
                  :disabled="sending"
                  :placeholder="item.placeholder" />
                <div
                  v-if="fieldErrors[item.key]"
                  class="field-path-error">
                  {{ fieldErrors[item.key] }}
                </div>
              </div>
            </div>
            <div
              v-else
              class="field-path-empty">
              请先在参数设置中添加请求参数
            </div>
            <bk-button
              class="field-path-send"
              :loading="sending"
              outline
              theme="primary"
              @click="send">
              发送请求
            </bk-button>
          </template>
        </div>
        <bk-input
          v-model="sampleText"
          class="field-path-sample"
          :placeholder="samplePlaceholder"
          type="textarea"
          @change="parsePaths" />
        <div
          v-if="sampleError"
          class="field-path-error is-static">
          {{ sampleError }}
        </div>
      </div>
      <div
        class="field-path-param"
        :class="{ 'is-error': pathError }">
        <div class="field-path-label">
          选择字段路径
        </div>
        <bk-select
          v-model="selectedPath"
          :clearable="false"
          :disabled="paths.length === 0"
          filterable
          :placeholder="paths.length ? '请选择字段路径' : '请先提供响应 JSON'">
          <bk-option
            v-for="path in paths"
            :id="path"
            :key="path"
            :name="path" />
        </bk-select>
        <div
          v-if="pathError"
          class="field-path-error">
          {{ pathError }}
        </div>
      </div>
    </div>
  </bk-dialog>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';

  import GameLinkedSelect from '@views/tools/api-tool/components/game-linked-select.vue';
  import ToolTimeRangePicker from '@views/tools/api-tool/components/tool-time-range-picker.vue';
  import { formatTimeRangeFieldLabel } from '@views/tools/tools-square/utils/time-range-value';

  import type { LinkParam } from '../selector-link';
  import { collectJsonPaths, type SelectorBinding } from '../ui-extension';

  interface CallParam {
    key: string;
    varName: string;
    label: string;
    required: boolean;
    placeholder: string;
    fieldCategory: string;
    binding?: SelectorBinding;
  }

  const props = withDefaults(defineProps<{
    isShow: boolean;
    title?: string;
    callMode?: 'submit' | 'poll';
    method: string;
    url: string;
    taskIdPath?: string;
    fallbackTaskId?: string;
    getParams?: () => Array<Record<string, unknown>>;
  }>(), {
    title: '从提交响应选择任务 ID',
    callMode: 'submit',
    taskIdPath: 'data.task_id',
    fallbackTaskId: '',
    getParams: undefined,
  });

  const emit = defineEmits<{
    (e: 'update:isShow', value: boolean): void;
    (e: 'confirm', path: string): void;
    (e: 'send-request', payload: { stage: 'submit' | 'poll'; taskId?: string; values?: Record<string, unknown> }): void;
  }>();

  const sampleText = ref('');
  const sampleCache = ref<{ submit: string; poll: string }>({ submit: '', poll: '' });
  const lastSubmitRecord = ref<unknown>(null);
  const sampleError = ref('');
  const pathError = ref('');
  const selectedPath = ref('');
  const paths = ref<string[]>([]);
  const callOpen = ref(false);
  const taskId = ref('');
  const callValues = ref<Record<string, any>>({});
  const callParams = ref<CallParam[]>([]);
  const fieldErrors = ref<Record<string, string>>({});
  const sending = ref(false);
  const samplePlaceholder = '在此输入或粘贴响应 JSON，也可通过「调用提交接口」获取。\n例如 {"data":{"task_id":"task-001"}}';

  const callLabel = computed(() => (props.callMode === 'poll' ? '调用轮询接口' : '调用提交接口'));
  const callTip = computed(() => (
    props.callMode === 'poll'
      ? '请先填写接口 URL。发送后会使用下方任务 ID 和已配置的附加参数调用一次轮询接口。'
      : '请先填写请求参数。发送后会调用提交接口，可能在上游创建任务。本次只获取提交响应。'
  ));

  const isTimeRange = (category: string) => category === 'time_range_select' || category === 'time-ranger';
  const isTimePoint = (category: string) => category === 'time_select' || category === 'time-picker';

  const placeholderOf = (category: string) => {
    if (category === 'game_account') return '请选择游戏账号';
    if (
      category === 'game_business'
      || category === 'person_select'
      || category === 'single_person_select'
      || isTimeRange(category)
      || isTimePoint(category)
    ) {
      return '请选择';
    }
    return '请输入';
  };

  const peerParams = computed<LinkParam[]>(() => callParams.value.map(item => ({
    raw_name: item.key,
    var_name: item.varName,
    field_category: item.fieldCategory,
    selector_binding: item.binding,
    value: callValues.value[item.key],
  })));

  const readByPath = (payload: unknown, path: string) => path.split('.').filter(Boolean)
    .reduce<unknown>((current, key) => {
      if (!current || typeof current !== 'object') return undefined;
      return (current as Record<string, unknown>)[key];
    }, payload);

  const parseRecord = (payload: unknown) => {
    if (typeof payload === 'string') {
      try {
        return JSON.parse(payload);
      } catch {
        return null;
      }
    }
    return payload ?? null;
  };

  const taskIdFromRecord = (path: string) => {
    const record = lastSubmitRecord.value;
    const trimmed = path.trim();
    if (!record || !trimmed) return '';
    const value = readByPath(record, trimmed);
    if (value === undefined || value === null || value === '') return '';
    if (typeof value === 'object') return '';
    return String(value);
  };

  const rememberSubmitRecord = (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    const parsed = parseRecord(trimmed);
    if (parsed && typeof parsed === 'object') lastSubmitRecord.value = parsed;
  };

  const loadParams = () => {
    const rows = (props.getParams?.() || []).filter(item => item.is_show !== false && item.is_show !== 'false');
    const nextValues: Record<string, any> = {};
    callParams.value = rows.map((item, index) => {
      const varName = item.var_name == null ? '' : String(item.var_name);
      const displayName = item.display_name == null || item.display_name === ''
        ? (varName || '未命名参数')
        : String(item.display_name);
      const rawName = item.raw_name == null ? '' : String(item.raw_name);
      // 绑定里记的是 raw_name（参数名加传参位置），不能改成短参数名。
      const key = rawName || varName || `param-${index}`;
      const fieldCategory = String(item.field_category || 'input');
      const preset = isTimeRange(fieldCategory) ? (item.time_range ?? item.default_value) : item.default_value;
      nextValues[key] = preset ?? '';
      return {
        key,
        varName,
        label: isTimeRange(fieldCategory)
          ? (formatTimeRangeFieldLabel(item) || displayName)
          : (varName ? `${displayName}(${varName})` : displayName),
        required: item.required === true || item.required === 'true',
        placeholder: placeholderOf(fieldCategory),
        fieldCategory,
        binding: item.selector_binding as SelectorBinding | undefined,
      };
    });
    callValues.value = nextValues;
  };

  const parsePaths = () => {
    sampleError.value = '';
    const text = sampleText.value.trim();
    if (!text) {
      paths.value = [];
      selectedPath.value = '';
      return;
    }
    try {
      const parsed = JSON.parse(text);
      paths.value = collectJsonPaths(parsed);
      if (props.callMode === 'submit' && parsed && typeof parsed === 'object') {
        lastSubmitRecord.value = parsed;
      }
      if (!paths.value.includes(selectedPath.value)) selectedPath.value = '';
    } catch {
      paths.value = [];
      selectedPath.value = '';
      sampleError.value = 'JSON 无法解析';
    }
  };

  watch(() => props.isShow, (show) => {
    if (!show) {
      sampleCache.value[props.callMode] = sampleText.value;
      if (props.callMode === 'submit') rememberSubmitRecord(sampleText.value);
      sending.value = false;
      selectedPath.value = '';
      pathError.value = '';
      fieldErrors.value = {};
      return;
    }
    sampleText.value = sampleCache.value[props.callMode] || '';
    selectedPath.value = '';
    pathError.value = '';
    fieldErrors.value = {};
    sampleError.value = '';
    parsePaths();
    selectedPath.value = '';
    loadParams();
    if (props.callMode === 'poll') {
      taskId.value = taskIdFromRecord(props.taskIdPath || '') || props.fallbackTaskId.trim();
    }
  });

  watch(() => props.fallbackTaskId, (value) => {
    if (!props.isShow || props.callMode !== 'poll' || taskId.value.trim()) return;
    const next = value.trim();
    if (next) taskId.value = next;
  });

  const finishSend = () => {
    sending.value = false;
  };

  const setSample = (payload: unknown) => {
    sending.value = false;
    const mode = props.callMode;
    if (payload == null) {
      sampleText.value = '';
      sampleCache.value[mode] = '';
      sampleError.value = '';
      paths.value = [];
      selectedPath.value = '';
      return;
    }
    sampleText.value = JSON.stringify(payload, null, 2);
    sampleCache.value[mode] = sampleText.value;
    if (mode === 'submit') lastSubmitRecord.value = parseRecord(payload);
    parsePaths();
    selectedPath.value = '';
  };

  const isBlank = (value: unknown) => {
    if (Array.isArray(value)) {
      return value.length === 0 || value.every(item => item === '' || item === null || item === undefined);
    }
    if (typeof value === 'string') return value.trim() === '';
    if (typeof value === 'number') return false;
    return value === null || value === undefined;
  };

  const send = () => {
    if (sending.value) return;
    if (!props.url) {
      sampleError.value = '请先填写接口 URL';
      return;
    }
    const errors: Record<string, string> = {};
    if (props.callMode === 'poll' && !taskId.value.trim()) {
      errors.taskId = '不能为空';
    }
    if (props.callMode === 'submit') {
      callParams.value.forEach((item) => {
        if (item.required && isBlank(callValues.value[item.key])) errors[item.key] = '不能为空';
      });
    }
    const hiddenMissing = (props.getParams?.() || []).some((item) => {
      const shown = item.is_show !== false && item.is_show !== 'false';
      if (shown) return false;
      if (!(item.required === true || item.required === 'true')) return false;
      const category = String(item.field_category || '');
      const value = category === 'time_range_select' || category === 'time-ranger'
        ? (item.time_range ?? item.default_value)
        : item.default_value;
      return isBlank(value);
    });
    fieldErrors.value = errors;
    if (Object.keys(errors).length) return;
    if (hiddenMissing) {
      sampleError.value = '请先填写必填参数';
      return;
    }
    sending.value = true;
    emit('send-request', {
      stage: props.callMode === 'poll' ? 'poll' : 'submit',
      taskId: taskId.value.trim(),
      values: { ...callValues.value },
    });
  };

  watch(callValues, () => {
    if (!Object.keys(fieldErrors.value).length) return;
    const next = { ...fieldErrors.value };
    Object.keys(next).forEach((key) => {
      if (key !== 'taskId' && !isBlank(callValues.value[key])) delete next[key];
    });
    fieldErrors.value = next;
  }, { deep: true });

  watch(taskId, (value) => {
    if (value.trim() && fieldErrors.value.taskId) {
      const next = { ...fieldErrors.value };
      delete next.taskId;
      fieldErrors.value = next;
    }
  });

  const close = () => {
    emit('update:isShow', false);
  };

  const confirm = () => {
    if (!selectedPath.value) {
      pathError.value = '请选择字段路径';
      return;
    }
    pathError.value = '';
    emit('confirm', selectedPath.value);
    emit('update:isShow', false);
  };

  defineExpose({ setSample, finishSend });
</script>
<style lang="postcss" scoped>
  .field-path-dialog {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-24);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .field-path-json {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .field-path-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    line-height: var(--bk-theme-line-height-sm);
  }

  .field-path-call-toggle {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    cursor: pointer;
    background: transparent;
    border: 0;
  }

  .field-path-call-toggle :deep(.audit-icon) {
    font-size: 12px;
    line-height: 12px;
  }

  .field-path-call {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
    padding: var(--bk-theme-space-12);
    background: var(--bk-theme-surface-muted);
    border-radius: var(--bk-theme-radius-8);
  }

  .field-path-url,
  .field-path-tip {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
  }

  .field-path-method {
    display: inline-flex;
    align-items: center;
    height: 22px;
    padding: 0 var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-brand-1);
    background: var(--bk-theme-color-brand-5);
    border-radius: var(--bk-theme-radius-4);
  }

  .field-path-tip-icon {
    flex: none;
    font-size: 16px;
    line-height: 16px;
  }

  .field-path-param {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-form-label-gap);
    min-width: 0;
  }

  .field-path-error {
    position: absolute;
    top: 100%;
    left: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 16px;
    color: var(--bk-theme-status-danger-text);
  }

  .field-path-error.is-static {
    position: static;
  }

  .field-path-param.is-error :deep(.bk-input),
  .field-path-param.is-error :deep(.bk-select-trigger),
  .field-path-param.is-error :deep(.tags-container),
  .field-path-param.is-error :deep(.bk-date-picker-editor) {
    border-color: var(--bk-theme-status-danger-text);
  }

  .field-path-label {
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .is-required {
    margin-left: 2px;
    color: var(--bk-theme-status-danger-text);
  }

  .field-path-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: var(--bk-theme-space-16) var(--bk-theme-space-12);
  }

  .field-path-param.is-range {
    grid-column: 1 / -1;
  }

  .field-path-dialog :deep(.__bk_date_picker__) {
    display: flex !important;
    align-items: center;
    width: 100% !important;
    height: 32px !important;
    min-height: 32px;
    background: var(--bk-theme-surface-default) !important;
    box-sizing: border-box;
  }

  .field-path-dialog :deep(.__bk_date_picker__ .date-icon) {
    flex: none;
    background: transparent !important;
  }

  .field-path-dialog :deep(.__bk_date_picker__ .date-content) {
    flex: 1 1 auto;
    height: auto !important;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap !important;
    text-overflow: ellipsis;
    background: transparent !important;
  }

  .field-path-dialog :deep(.__bk_date_picker__ .date-content *) {
    white-space: nowrap !important;
  }

  .field-path-poll {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: var(--bk-theme-space-8);
    align-items: end;
  }

  .field-path-control {
    width: 100%;
  }

  .field-path-send {
    align-self: flex-start;
    height: 32px;
  }

  .field-path-poll .field-path-send {
    align-self: end;
  }

  .field-path-sample :deep(textarea) {
    height: 96px;
    min-height: 96px;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .field-path-dialog :deep(.bk-select.is-disabled .bk-select-trigger) {
    background: var(--bk-theme-surface-subtle);
  }

  .field-path-empty {
    color: var(--bk-theme-text-weak);
  }
</style>
