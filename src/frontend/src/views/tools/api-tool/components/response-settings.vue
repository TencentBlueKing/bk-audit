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
  <card-part title="接口响应设置">
    <template #content>
      <div class="response-settings">
        <div class="response-field is-compact">
          <div class="response-label">
            接口响应方式
          </div>
          <bk-radio-group
            v-model="config.mode"
            type="card">
            <bk-radio-button label="sync">
              同步返回
            </bk-radio-button>
            <bk-radio-button label="async">
              异步任务
            </bk-radio-button>
          </bk-radio-group>
        </div>

        <template v-if="config.mode === 'async'">
          <div class="response-field">
            <div class="response-label is-strong is-required">
              获取结果方式
            </div>
            <bk-radio-group v-model="config.result_mode">
              <bk-radio label="poll">
                轮询查询接口
              </bk-radio>
              <span v-bk-tooltips="{ content: '功能开发中...' }">
                <bk-radio
                  disabled
                  label="callback">
                  接收回调
                </bk-radio>
              </span>
            </bk-radio-group>
          </div>

          <div class="response-block">
            <div class="response-section">
              配置轮询请求
            </div>
            <div class="response-poll-grid">
              <div class="response-field is-compact">
              <div class="response-label is-required">
                轮询请求方式
              </div>
              <bk-radio-group
                v-model="config.method"
                type="card"
                @change="syncPosition">
                <bk-radio-button label="GET" />
                <bk-radio-button label="POST" />
              </bk-radio-group>
              </div>
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.url }">
                <div class="response-label is-required">
                  轮询查询 URL
                </div>
              <bk-input
                v-model="config.url"
                placeholder="例如 https://example.com/tasks/status" />
              <div
                v-if="fieldErrors.url"
                class="extra-error">
                {{ fieldErrors.url }}
              </div>
              </div>
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.interval }">
                <div class="response-label is-required">
                  轮询间隔（秒）
                </div>
              <bk-input
                v-model="config.interval_seconds"
                :max="3600"
                :min="10"
                type="number" />
              <div
                v-if="fieldErrors.interval"
                class="extra-error">
                {{ fieldErrors.interval }}
              </div>
              </div>
            </div>
          </div>

          <div class="response-block is-tight">
            <div class="response-label is-strong">
              轮询参数
            </div>
          <div class="response-panel">
            <div class="response-position">
            <div class="response-label is-strong is-required">
              任务 ID 传参位置
            </div>
            <bk-radio-group v-model="config.task_id_position">
              <bk-radio
                v-if="config.method !== 'POST'"
                label="query">
                Query 参数
              </bk-radio>
              <bk-radio
                v-if="config.method === 'POST'"
                label="body">
                Body
              </bk-radio>
              <bk-radio label="path">
                URL 路径
              </bk-radio>
            </bk-radio-group>
            <div class="response-hint">
              <audit-icon
                class="response-hint-icon"
                type="tishi" />
              <span>{{ positionHint }}</span>
            </div>
            </div>
            <div class="response-two is-close">
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.task_id_path }">
                <div class="response-label is-required">
                  <span
                    v-bk-tooltips="{ content: '从提交接口的返回结果中读取任务 ID，例如 data.task_id。' }"
                    class="underline-dashed">
                    任务 ID 取值路径
                  </span>
                </div>
                <div class="response-path">
                  <bk-input
                    v-model="config.task_id_path"
                    placeholder="例如 data.task_id" />
                  <button
                    class="schema-btn"
                    type="button"
                    @click="openPicker('task_id_path')">
                    <audit-icon type="ziduan" />
                  </button>
                </div>
                <div
                  v-if="fieldErrors.task_id_path"
                  class="extra-error">
                  {{ fieldErrors.task_id_path }}
                </div>
              </div>
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.task_id_name }">
                <div class="response-label is-required">
                  <span
                    v-bk-tooltips="{ content: '轮询时用这个名称发送任务 ID，值取自提交结果。' }"
                    class="underline-dashed">
                    {{ taskIdNameLabel }}
                  </span>
                </div>
                <bk-input v-model="config.task_id_name" />
                <div
                  v-if="fieldErrors.task_id_name"
                  class="extra-error">
                  {{ fieldErrors.task_id_name }}
                </div>
              </div>
            </div>
            <div class="extra-divider" />
            <div class="extra-block">
              <div
                v-for="(item, index) in config.extra_params"
                :key="index"
                class="extra-row">
                <div
                  class="response-field is-compact"
                  :class="{ 'is-error': extraErrors[index]?.name }">
                  <div
                    v-if="index === 0"
                    class="response-label is-required">
                    {{ extraNameLabel }}
                  </div>
                  <bk-input
                    v-model="item.name"
                    placeholder="例如 scope"
                    @blur="markExtra(item)" />
                  <div
                    v-if="extraErrors[index]?.name"
                    class="extra-error">
                    {{ extraErrors[index].name }}
                  </div>
                </div>
                <div class="response-field is-compact extra-source">
                  <div
                    v-if="index === 0"
                    class="response-label is-required">
                    值来源
                  </div>
                  <bk-select
                    v-model="item.source"
                    :clearable="false">
                    <bk-option
                      id="fixed"
                      name="固定值" />
                    <bk-option
                      id="response_field"
                      name="提交响应字段" />
                  </bk-select>
                </div>
                <div
                  class="response-field is-compact"
                  :class="{ 'is-error': extraErrors[index]?.value }">
                  <div
                    v-if="index === 0"
                    class="response-label is-required">
                    取值
                  </div>
                  <div
                    v-if="item.source === 'response_field'"
                    class="response-path">
                    <bk-input
                      v-model="item.value"
                      placeholder="例如 data.scope"
                      @blur="markExtra(item)" />
                    <button
                      class="schema-btn"
                      type="button"
                      @click="openExtraPicker(index)">
                      <audit-icon type="ziduan" />
                    </button>
                  </div>
                  <bk-input
                    v-else
                    v-model="item.value"
                    placeholder="固定值，如 all"
                    @blur="markExtra(item)" />
                  <div
                    v-if="extraErrors[index]?.value"
                    class="extra-error">
                    {{ extraErrors[index].value }}
                  </div>
                </div>
                <button
                  class="extra-remove"
                  type="button"
                  @click="config.extra_params.splice(index, 1)">
                  <audit-icon type="reduce-fill" />
                </button>
              </div>
              <bk-button
                class="extra-add"
                text
                theme="primary"
                @click="addExtra">
                <audit-icon type="add" />
                添加附加参数
              </bk-button>
            </div>
          </div>
          </div>

          <div class="response-block">
            <div class="response-end">
              <span class="response-section">判断任务何时结束</span>
              <span class="response-end-hint">
                <audit-icon
                  class="response-end-icon"
                  type="tishi" />
                <span>轮询返回 JSON 时，命中成功或失败状态即停止，其他有效状态继续查询。等待上限从提交任务开始计算</span>
              </span>
            </div>
            <div class="response-two">
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.status_path }">
                <div class="response-label is-required">
                  响应中的任务状态路径
                </div>
              <div class="response-path">
                <bk-input
                  v-model="config.status_path"
                  placeholder="例如 status" />
                <button
                  class="schema-btn"
                  type="button"
                  @click="openPicker('status_path')">
                  <audit-icon type="ziduan" />
                </button>
              </div>
              <div
                v-if="fieldErrors.status_path"
                class="extra-error">
                {{ fieldErrors.status_path }}
              </div>
              </div>
              <div
                class="response-field is-compact"
                :class="{ 'is-error': fieldErrors.timeout }">
                <div class="response-label is-required">
                  任务等待上限（分钟）
                </div>
              <bk-input
                v-model="config.timeout_minutes"
                :max="10080"
                :min="1"
                type="number" />
              <div
                v-if="fieldErrors.timeout"
                class="extra-error">
                {{ fieldErrors.timeout }}
              </div>
              </div>
            </div>
          </div>
          <div class="response-two">
            <div
              class="response-field is-compact"
              :class="{ 'is-error': fieldErrors.success_value }">
              <div class="response-label is-required">
                成功状态值
              </div>
              <bk-input
                v-model="config.success_value"
                placeholder="例如 succeeded" />
              <div
                v-if="fieldErrors.success_value"
                class="extra-error">
                {{ fieldErrors.success_value }}
              </div>
            </div>
            <div
              class="response-field is-compact"
              :class="{ 'is-error': fieldErrors.failure_value }">
              <div class="response-label is-required">
                失败状态值
              </div>
              <bk-input
                v-model="config.failure_value"
                placeholder="例如 failed" />
              <div
                v-if="fieldErrors.failure_value"
                class="extra-error">
                {{ fieldErrors.failure_value }}
              </div>
            </div>
          </div>
        </template>

        <div
          v-if="summaryError"
          class="response-form-error">
          {{ summaryError }}
        </div>

        <div class="response-debug">
          <bk-button
            outline
            theme="primary"
            @click="requestDebug">
            接口调试
          </bk-button>
          <span
            v-if="debugState.processing"
            class="response-debug-result is-processing">
            <audit-icon
              class="rotate-loading"
              type="loading" />
            调试中
          </span>
          <span
            v-else-if="redebugHint"
            class="response-debug-result is-warning">
            <audit-icon type="alert" />
            配置已修改，请重新调试
          </span>
          <span
            v-else-if="debugState.missingExecution"
            class="response-debug-result is-warning">
            <audit-icon type="alert" />
            请先完成一次成功的完整调试
          </span>
          <span
            v-else-if="showDebugSuccess"
            class="response-debug-result is-success">
            <audit-icon type="corret-fill" />
            调试成功
          </span>
          <span
            v-else-if="showDebugFailure"
            class="response-debug-result is-failure">
            <audit-icon type="delete-fill" />
            调试失败
          </span>
            <bk-button
              v-if="isEditMode"
              class="response-records"
              text
              theme="primary"
              @click="emit('open-records')">
              <svg
                aria-hidden="true"
                class="response-records-icon"
                fill="none"
                height="12"
                viewBox="0 0 14 12"
                width="14">
                <path
                  clip-rule="evenodd"
                  d="M7.83455 0C11.2342 0 14 2.6916 14 6C14 9.3084 11.2342 12 7.83455 12V11.04C10.6901 11.04 13.0135 8.7792 13.0135 6C13.0135 3.2208 10.6901 0.96 7.83455 0.96C5.06232 0.96 2.79813 3.09264 2.66816 5.76H4.43912L2.21956 8.25408L0 5.76H1.67527C1.80549 2.56248 4.51755 0 7.83455 0ZM8.04635 3.27273V6.13636H11.3539V7.09091H7.02863V3.27273H8.04635Z"
                  fill="currentColor"
                  fill-rule="evenodd" />
              </svg>
              调试记录
            </bk-button>
        </div>
      </div>
      <field-path-dialog
        ref="dialogRef"
        v-model:is-show="pickerShow"
        :call-mode="pickerCallMode"
        :get-params="getParams"
        :method="pickerMethod"
        :fallback-task-id="fallbackTaskId"
        :task-id-path="config.task_id_path"
        :title="pickerTitle"
        :url="pickerUrl"
        @confirm="applyPath"
        @send-request="onRequestSample" />
    </template>
  </card-part>
</template>
<script setup lang="ts">
  import { computed, nextTick, ref, watch } from 'vue';

  import CardPart from '@views/tool-manage-shared/create-tool/components/card-part.vue';

  import { extraParamErrors, type ResponseConfig } from '../ui-extension';

  import FieldPathDialog from './field-path-dialog.vue';

  interface SampleRequest {
    stage?: 'submit' | 'poll';
    taskId?: string;
    values?: Record<string, unknown>;
  }

  const props = withDefaults(defineProps<{
    config: ResponseConfig;
    submitUrl: string;
    submitMethod: string;
    redebugHint: boolean;
    formError?: string;
    debugState: { done: boolean; success: boolean; processing?: boolean; missingExecution?: boolean };
    isEditMode?: boolean;
    debugAttempted?: boolean;
    fallbackTaskId?: string;
    getParams?: () => Array<Record<string, unknown>>;
    requestSample: (payload?: SampleRequest) => Promise<unknown>;
  }>(), {
    isEditMode: false,
    debugAttempted: false,
    fallbackTaskId: '',
    formError: '',
    getParams: undefined,
  });

  const emit = defineEmits<{
    (e: 'debug'): void;
    (e: 'open-records'): void;
  }>();

  const showCurrentDebugResult = computed(() => (
    props.debugState.done && (!props.isEditMode || props.debugAttempted)
  ));
  const showDebugSuccess = computed(() => showCurrentDebugResult.value && props.debugState.success);
  const showDebugFailure = computed(() => showCurrentDebugResult.value && !props.debugState.success);
  const pickerShow = ref(false);
  const extraTouchTick = ref(0);
  const checkedExtras = new WeakSet<object>();
  const pickerTarget = ref<'task_id_path' | 'status_path' | 'extra'>('task_id_path');
  const pickerExtraIndex = ref(-1);
  const dialogRef = ref<InstanceType<typeof FieldPathDialog>>();

  const taskIdNameLabel = computed(() => (
    props.config.task_id_position === 'path' ? 'URL 路径变量' : '任务 ID 参数名'
  ));
  const positionHint = computed(() => {
    const path = props.config.task_id_path.trim() || '{任务 ID 取值路径}';
    const name = props.config.task_id_name || 'task_id';
    if (props.config.task_id_position === 'path') {
      return `轮询时用提交结果中 ${path} 的值替换 URL 中的 {${name}}`;
    }
    if (props.config.task_id_position === 'body') {
      return `轮询时用提交结果中 ${path} 的值作为 ${name} 的值，放入 Body`;
    }
    return `轮询时用提交结果中 ${path} 的值作为 ${name} 的值，放入 Query 参数`;
  });
  const pickerUsesSubmit = computed(() => pickerTarget.value === 'task_id_path' || pickerTarget.value === 'extra');
  const pickerCallMode = computed(() => (pickerUsesSubmit.value ? 'submit' : 'poll'));
  const pickerTitle = computed(() => {
    if (pickerTarget.value === 'extra') return '从提交响应选择字段';
    return pickerTarget.value === 'task_id_path' ? '从提交响应选择任务 ID' : '从轮询响应选择任务状态';
  });
  const pickerMethod = computed(() => (
    pickerUsesSubmit.value ? props.submitMethod : props.config.method
  ));
  const pickerUrl = computed(() => (
    pickerUsesSubmit.value ? props.submitUrl : props.config.url
  ));
  const extraNameLabel = computed(() => (props.config.method === 'POST' ? 'Body参数' : 'Query参数'));
  const markExtra = (item: object) => {
    checkedExtras.add(item);
    extraTouchTick.value += 1;
  };
  const markAllExtras = () => {
    props.config.extra_params.forEach(item => checkedExtras.add(item));
    extraTouchTick.value += 1;
  };
  const extraErrors = computed(() => {
    const errors = extraParamErrors(props.config.extra_params);
    return extraTouchTick.value >= 0
      ? errors.map((error, index) => (
        checkedExtras.has(props.config.extra_params[index]) ? error : { name: '', value: '' }
      ))
      : errors;
  });
  const formChecked = ref(false);
  const integerInRange = (value: unknown, min: number, max: number) => {
    if (value === '' || value === null || value === undefined) return false;
    const number = Number(value);
    return Number.isInteger(number) && number >= min && number <= max;
  };
  const fieldErrors = computed(() => {
    if (!formChecked.value || props.config.mode !== 'async') return {} as Record<string, string>;
    const errors: Record<string, string> = {};
    if (!props.config.url.trim()) errors.url = '不能为空';
    if (!integerInRange(props.config.interval_seconds, 10, 3600)) errors.interval = '需为 10 至 3600 的整数';
    if (!props.config.task_id_path.trim()) errors.task_id_path = '不能为空';
    if (!props.config.task_id_name.trim()) errors.task_id_name = '不能为空';
    if (!props.config.status_path.trim()) errors.status_path = '不能为空';
    if (!integerInRange(props.config.timeout_minutes, 1, 10080)) errors.timeout = '需为 1 至 10080 的整数';
    const success = props.config.success_value.trim();
    const failure = props.config.failure_value.trim();
    if (!success) errors.success_value = '不能为空';
    if (!failure) errors.failure_value = '不能为空';
    else if (success && success === failure) {
      errors.success_value = '不能与失败状态值相同';
      errors.failure_value = '不能与成功状态值相同';
    }
    return errors;
  });

  const inlineResponseError = computed(() => (
    Object.keys(fieldErrors.value).length > 0
    || extraErrors.value.some(item => item.name || item.value)
  ));
  const summaryError = computed(() => {
    if (!props.formError || !inlineResponseError.value) return props.formError;
    const duplicated = new Set([
      '请填写轮询查询 URL',
      '轮询间隔需为 10 至 3600 的整数',
      '请填写任务 ID 取值路径和参数名',
      '请填写任务状态路径',
      '请填写成功和失败状态值',
      '成功和失败状态值不能相同',
      '等待上限需为 1 至 10080 的整数',
      '请补齐附加参数',
      '附加参数名不能重复',
    ]);
    return duplicated.has(props.formError) ? '' : props.formError;
  });

  const extraParamsValid = () => {
    markAllExtras();
    return extraParamErrors(props.config.extra_params).every(item => !item.name && !item.value);
  };

  const scrollToExtraError = () => {
    nextTick(() => {
      document.querySelector('.response-settings .response-field.is-error')
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  };

  const syncPosition = () => {
    if (props.config.method === 'GET' && props.config.task_id_position === 'body') {
      props.config.task_id_position = 'query';
    }
    if (props.config.method === 'POST' && props.config.task_id_position === 'query') {
      props.config.task_id_position = 'body';
    }
  };

  const openPicker = (target: 'task_id_path' | 'status_path') => {
    if (target === 'status_path' && !extraParamsValid()) {
      scrollToExtraError();
      return;
    }
    pickerTarget.value = target;
    pickerExtraIndex.value = -1;
    pickerShow.value = true;
  };

  const requestDebug = () => {
    formChecked.value = true;
    markAllExtras();
    emit('debug');
  };

  const openExtraPicker = (index: number) => {
    pickerTarget.value = 'extra';
    pickerExtraIndex.value = index;
    pickerShow.value = true;
  };

  const applyPath = (path: string) => {
    if (pickerTarget.value === 'extra') {
      const item = props.config.extra_params[pickerExtraIndex.value];
      if (item) item.value = path;
      return;
    }
    props.config[pickerTarget.value] = path;
  };

  const addExtra = () => {
    props.config.extra_params.push({ name: '', source: 'fixed', value: '' });
  };

  // 关闭后再打开的是新一轮试发，旧响应不能更新新弹窗或提前解除禁用。
  let sampleSeq = 0;
  watch(pickerShow, () => {
    sampleSeq += 1;
  }, { flush: 'sync' });

  const onRequestSample = async (payload?: SampleRequest) => {
    const seq = ++sampleSeq;
    try {
      const sample = await props.requestSample(payload);
      if (seq === sampleSeq && sample !== undefined) dialogRef.value?.setSample(sample);
    } catch {
      if (seq === sampleSeq) dialogRef.value?.setSample(null);
    } finally {
      if (seq === sampleSeq) dialogRef.value?.finishSend();
    }
  };
</script>
<style lang="postcss" scoped>
  .response-settings {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-form-item-gap);
    width: 100%;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .response-settings :deep(.bk-input),
  .response-settings :deep(.bk-input--text),
  .response-settings :deep(.bk-radio),
  .response-settings :deep(.bk-radio-label),
  .response-settings :deep(.bk-radio-button),
  .response-settings :deep(.bk-radio-button-label),
  .response-settings :deep(.bk-select-tag),
  .response-settings :deep(.bk-alert-title) {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .response-records {
    height: 20px;
    padding: 0;
  }

  .response-records :deep(.bk-button-text) {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .response-settings :deep(.bk-radio-group) {
    display: flex;
    gap: var(--bk-theme-space-24);
    width: fit-content;
  }

  .response-settings :deep(.bk-radio-card) {
    gap: 0;
  }

  .response-settings :deep(.bk-radio-card .bk-radio-button) {
    flex: none;
    min-width: 72px;
    height: 32px;
  }

  .response-settings :deep(.bk-radio-card .bk-radio-button-label) {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 32px;
    padding: 0 var(--bk-theme-space-8);
    line-height: var(--bk-theme-line-height-sm);
    text-align: center;
  }

  .response-block,
  .response-field,
  .response-two,
  .response-debug {
    max-width: 672px;
  }

  .response-block {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-16);
    width: 100%;
  }

  .response-block.is-tight {
    gap: var(--bk-theme-space-8);
  }

  .response-field,
  .response-panel {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .response-field.is-compact {
    gap: var(--bk-theme-form-label-gap);
  }

  .response-label {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .response-label.is-strong {
    color: var(--bk-theme-text-strong);
  }

  .response-section {
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .response-poll-grid {
    display: grid;
    grid-template-columns: 144px minmax(0, 360px) 136px;
    gap: var(--bk-theme-space-16);
    width: 100%;
  }

  .response-two {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: var(--bk-theme-space-16);
    width: 100%;
  }

  .response-two.is-close {
    gap: var(--bk-theme-space-12);
  }

  .response-position {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .response-hint {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    padding: 6px var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-alert-info-bg);
    border-radius: var(--bk-theme-control-radius);
  }

  .response-hint-icon {
    flex: none;
    font-size: 16px;
    line-height: 16px;
    color: var(--bk-theme-color-brand-2);
  }

  .response-label.is-required::after {
    margin-left: 2px;
    color: var(--bk-theme-status-danger-text);
    content: '*';
  }

  .response-panel {
    gap: var(--bk-theme-space-16);
    padding: var(--bk-theme-space-16);
    background: var(--bk-theme-surface-subtle);
    border-radius: var(--bk-theme-radius-8);
  }

  .response-block:has(.response-end) {
    max-width: none;
  }

  .response-block:has(.response-end) .response-two {
    max-width: 672px;
  }

  .response-end {
    display: flex;
    gap: var(--bk-theme-space-16);
    align-items: flex-start;
    max-width: none;
  }

  .response-end-hint {
    display: flex;
    flex: 1;
    gap: var(--bk-theme-space-8);
    align-items: flex-start;
    min-width: 0;
    font-size: var(--bk-theme-font-size-sm);
    font-weight: var(--bk-theme-font-weight-regular);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .response-end-icon {
    flex: none;
    margin-top: 2px;
    font-size: 16px;
  }

  .response-path {
    display: flex;
    align-items: stretch;
  }

  .response-path :deep(.bk-input) {
    flex: 1;
    min-width: 0;
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
  }

  .schema-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    color: var(--bk-theme-text-weak);
    cursor: pointer;
    background: var(--bk-theme-surface-default);
  }

  .schema-btn {
    flex: none;
    width: 32px;
    height: 32px;
    margin-left: -1px;
    border: 1px solid var(--bk-theme-border-strong);
    border-radius: 0 var(--bk-theme-control-radius) var(--bk-theme-control-radius) 0;
  }

  .schema-btn :deep(.audit-icon) {
    font-size: 16px;
    line-height: 16px;
  }

  .extra-divider {
    height: 0;
    border-top: 1px solid var(--bk-theme-border-default);
  }

  .extra-block {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .extra-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 120px minmax(0, 1fr) 16px;
    gap: var(--bk-theme-space-8);
    align-items: start;
  }

  .extra-row .extra-remove {
    margin-top: 0;
  }

  .extra-row:first-child .extra-remove {
    margin-top: 28px;
  }

  .response-field {
    position: relative;
  }

  .response-field.is-error:not(:has(.response-path)) :deep(.bk-input) {
    border-color: var(--bk-theme-status-danger-text) !important;
  }

  .response-field.is-error .response-path {
    border-radius: var(--bk-theme-control-radius);
    box-shadow: 0 0 0 1px var(--bk-theme-status-danger-text);
  }

  .response-field.is-error .response-path :deep(.bk-input),
  .response-field.is-error .response-path :deep(.bk-input--text),
  .response-field.is-error .response-path .schema-btn {
    box-shadow: none;
  }

  .extra-row:has(.extra-error) {
    padding-bottom: 20px;
  }

  .extra-error {
    position: absolute;
    top: 100%;
    left: 0;
    z-index: 1;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-status-danger-text);
    pointer-events: none;
  }

  .extra-source {
    width: 120px;
  }

  .extra-remove {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 32px;
    padding: 0;
    font-size: 16px;
    line-height: 16px;
    color: var(--bk-theme-text-weak);
    cursor: pointer;
    background: transparent;
    border: 0;
  }

  .extra-add {
    align-self: flex-start;
    height: 20px;
    padding: 0;
    margin-top: 5px;
  }

  .extra-add :deep(.audit-icon) {
    margin-right: var(--bk-theme-space-4);
    font-size: 14px;
    line-height: 14px;
    vertical-align: -2px;
  }

  .underline-dashed {
    text-decoration: underline;
    text-decoration-style: dashed;
    text-decoration-color: var(--bk-theme-border-strong);
    text-underline-offset: 5px;
    cursor: pointer;
  }

  .response-redebug,
  .response-form-error {
    margin-top: calc(var(--bk-theme-space-8) - var(--bk-theme-form-item-gap));
    margin-bottom: calc(var(--bk-theme-space-8) - var(--bk-theme-form-item-gap));
    color: var(--bk-theme-status-danger-text);
  }

  .response-debug-result {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .response-debug-result.is-success {
    color: var(--bk-theme-status-success-text);
  }

  .response-debug-result.is-failure {
    color: var(--bk-theme-status-danger-text);
  }

  .response-debug-result.is-warning {
    color: var(--bk-theme-status-warn-text);
  }

  .response-debug-result.is-processing {
    color: var(--bk-theme-status-info-text);
  }

  .response-debug {
    display: flex;
    gap: var(--bk-theme-space-16);
    align-items: center;
  }

  .response-records-icon {
    display: block;
    flex: none;
    width: 14px;
    height: 12px;
    margin: 0;
  }
</style>
