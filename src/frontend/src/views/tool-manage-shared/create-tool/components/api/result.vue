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
  <bk-sideslider
    v-model:isShow="isShow"
    ext-cls="api-debug-sideslider"
    quick-close
    :title="t('接口调试')"
    transfer
    :width="600"
    @close="handleClose">
    <div class="info debug-block">
      <div class="title">
        {{ t('请求信息') }}
      </div>
      <div class="info-concent">
        <!-- <div class="left"> -->
        <div class="info-concent-item">
          <div class="info-concent-item-left">
            URL:
          </div>
          <div class="info-concent-item-value">
            {{ apiConfig.url }}
          </div>
        </div>
        <div class="info-concent-item">
          <div class="info-concent-item-left">
            {{ t('请求方法') }}:
          </div>
          <div class="info-concent-item-value">
            {{ apiConfig.method }}
          </div>
        </div>
        <div class="info-concent-item">
          <div class="info-concent-item-left">
            {{ t('认证方式') }}:
          </div>
          <div class="info-concent-item-value">
            {{ getMethodText(apiConfig.auth_config.method) }}
          </div>
        </div>
        <div class="info-concent-item">
          <div class="info-concent-item-left">
            {{ t('请求头') }}:
          </div>
          <div class="info-concent-item-value">
            <div v-if="apiConfig.headers.length === 0">
              --
            </div>
            <div v-else>
              <div
                v-for="(item, index) in apiConfig.headers"
                :key="index">
                <div class="item-headers-item">
                  {{ item.key || "--" }} = {{ item.value || "--" }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
    <div class="params debug-block">
      <div
        v-if="isParams"
        class="title">
        {{ t('接口参数') }}
      </div>
      <bk-form
        v-if="isParams"
        ref="formRef"
        class="example"
        form-type="vertical"
        :model="formModel"
        :rules="rules">
        <span
          v-for="(item, index) in list"
          :key="index">
          <bk-form-item
            v-if="handleIsShow(item.is_show)"
            :property="item.raw_name"
            :required="item.required === 'true'">
            <template
              #label>
              <bk-popover
                v-if="item.description !== ''"
                placement="top"
                theme="dark">
                <span class="dashed-underline">{{ item.display_name === '' ? item.var_name
                  : `${item.display_name}(${item.var_name})` }}</span>
                <template #content>
                  <div>{{ t(item.description) }}</div>
                </template>
              </bk-popover>
              <span v-if="item.description ===''">{{ item.display_name === '' ? item.var_name
                : `${item.display_name}(${item.var_name})` }}</span>
            </template>
            <span>
              <bk-input
                v-if="item.field_category == 'number_input'"
                v-model="formModel[item.raw_name]"
                clearable
                type="number" />
              <audit-user-selector-tenant
                v-else-if="item.field_category === 'person_select'"
                v-model="formModel[item.raw_name]"
                allow-create />
              <div
                v-else-if="item.field_category === 'time_range_select' || item.field_category === 'time-ranger'"
                @mouseenter.stop="handleMouseEnterTimeRange(item.raw_name)"
                @mouseleave.stop="handleMouseLeaveTimeRange">

                <date-picker
                  v-model="formModel[item.raw_name]"
                  style="width: 100%" />
                <audit-icon
                  v-show="MouseEnterTimeRange === item.raw_name && formModel[item.raw_name].length > 0"
                  class="delete-fill-btn"
                  type="delete-fill"
                  @click.stop="handleDeleteTimeRange(item.raw_name)" />
              </div>

              <bk-date-picker
                v-else-if="item.field_category === 'time_select' || item.field_category === 'time-picker'"
                v-model="formModel[item.raw_name]"
                append-to-body
                clearable
                style="width: 100%"
                type="datetime" />
              <bk-input
                v-else
                v-model="formModel[item.raw_name]"
                clearable />
            </span>
          </bk-form-item>
        </span>
      </bk-form>
      <bk-button
        theme="primary"
        @click="handleDebug">
        {{ t('调试') }}
      </bk-button>
    </div>
    <div class="info result-panel">
      <div class="title">
        {{ t('响应结果') }}
      </div>
      <div
        v-if="!isErr && (isNoSuccess || isNOJson)"
        class="err">
        <audit-icon
          class="alert"
          type="alert" />
        <span>{{ t( isNOJson ? '工具目前仅支持解析Json格式的数据' : '工具调试接口失败') }}</span>
      </div>
      <div
        v-if="isDebug && parsedResult !== undefined"
        class="json-scroll">
        <div class="result">
          <pre class="json-result">
            <json-viewer
              copyable
              :expand-depth="99"
              theme="jv-light"
              :value="parsedResult" />
          </pre>
        </div>
      </div>
      <bk-exception
        v-if="isErr && (!isNoSuccess && !isNOJson)"
        :description="t('数据查询失败')"
        type="500" />
    </div>
  </bk-sideslider>
</template>
<script setup lang="ts">
  import { computed, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import ToolManageService from '@service/tool-manage';

  import { DateRange } from '@blueking/date-picker';

  import { formatDate } from '@utils/assist/timestamp-conversion';

  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';

  interface FormItem {
    display_name: string;
    description: string;
    required:string;
    field_category: string;
    default_value?: any;
    time_range?: any;
    var_name: string;
    raw_name: string;
    is_show: boolean | string;
    position: string;
  }
  interface Props {
    apiConfig: Record<string, any>,
    isParams: boolean,
    authList:Array<{
      id: string,
      name: string
    }>,
    isSuccess: boolean
  }
  interface Exposes {
    init: (data: FormItem[]) => void;
  }

  interface Emits {
    (e: 'deBugDone', id: string, is: boolean): void
  }

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();
  const isErr = ref(false);
  const isNoSuccess = ref(false);
  const isDebug = ref(false);
  const isNOJson = ref(false);
  const { t } = useI18n();
  const { messageSuccess } = useMessage();
  const formRef = ref();
  const isShow = ref(false);
  const formModel = ref<Record<string, any>>({});
  const rules = ref({});

  const list = ref<FormItem[]>([]);

  const result = ref();
  // 只在响应字符串变化时解析一次。模板里每次 JSON.parse 都会换成新对象，
  // json-viewer 会整树重绘，侧栏测高跟着来回跳。
  const parsedResult = computed(() => {
    const raw = result.value;
    if (raw === null || raw === undefined || raw === '') return undefined;
    try {
      return JSON.parse(raw);
    } catch {
      return undefined;
    }
  });
  const MouseEnterTimeRange = ref<string| null>(null);

  const getMethodText = (method: string) => props.authList?.find(item => item.id === method)?.name;
  const handleMouseEnterTimeRange = (e: string) => {
    MouseEnterTimeRange.value = e;
  };
  const handleMouseLeaveTimeRange = () => {
    MouseEnterTimeRange.value = null;
  };

  // 时间组件删除
  const handleDeleteTimeRange = (rawName: string) => {
    formModel.value[rawName] = [];
  };
  const {
    run: fetchToolsDebug,
  } = useRequest(ToolManageService.fetchToolsDebug, {
    defaultValue: {},
    onSuccess: () => {
    },
  });

  const handleIsShow = (val: boolean | string) => val === true || val === 'true';
  // 处理表单字段值转换
  const processFieldValue = (field: FormItem) => {
    const value = formModel.value[field.raw_name];

    if (field.field_category === 'time_range_select' || field.field_category === 'time-ranger') {
      const date = new DateRange(value, 'YYYY-MM-DD HH:mm:ss', window.timezone);
      return [date.startDisplayText, date.endDisplayText];
    }

    if (field.field_category === 'time_select' || field.field_category === 'time-picker') {
      return formatDate(value);
    }
    if (field.field_category === 'person_select') {
      let arr: any[] = [];
      if (Array.isArray(value)) {
        arr = value;
      } else if (value) {
        arr = [value];
      }
      const normalized = arr
        .map((u) => {
          if (!u) return '';
          if (typeof u === 'string') return u;
          return u.id
            || u.bk_username
            || u.username
            || u.login_name
            || u.name
            || u.display_name
            || '';
        })
        .filter(Boolean);
      return normalized.join(',');
    }
    return value;
  };

  // 构建调试请求参数
  const buildDebugParams = () => list.value.map(field => ({
    raw_name: field.raw_name,
    value: processFieldValue(field),
  }));

  // 处理调试响应结果
  const handleDebugResponse = (res: any) => {
    if (res && res.data) {
      switch (res.data.err_type) {
      case 'non_json_response':
        isErr.value = false;
        isNoSuccess.value = false;
        isNOJson.value = true;
        result.value = JSON.stringify(res.data);
        emits('deBugDone', '', false);
        break;
      case 'request_error':
        isErr.value = true;
        isNoSuccess.value = false;
        isNOJson.value = false;
        emits('deBugDone', '', false);
        break;
      case 'none':
        if (res.data.status_code !== 200) {
          isErr.value = false;
          isNoSuccess.value = true;
          isNOJson.value = false;
          result.value = JSON.stringify(res.data.result);
          emits('deBugDone', '', false);
        } else {
          messageSuccess('调试成功');
          isErr.value = false;
          isNoSuccess.value = false;
          isNOJson.value = false;
          result.value = JSON.stringify(res.data.result);
          emits('deBugDone', JSON.stringify(res.data.result), true);
        }
        break;
      }
    } else {
      isErr.value = true;
      isNoSuccess.value = false;
      emits('deBugDone', '', false);
    }
  };

  // 执行调试请求
  const executeDebugRequest = () => {
    isDebug.value = true;
    result.value = null;

    const config = {
      api_config: props.apiConfig,
      input_variable: props.isParams ? list.value : [],
      output_config: {
        enable_grouping: true,
        groups: [],
      },
    };

    const params = buildDebugParams();

    fetchToolsDebug({
      tool_type: 'api',
      config,
      params: props.isParams ? {
        tool_variables: params,
      } : {},
    }).then(handleDebugResponse);
  };

  // 调试
  const handleDebug = () => {
    result.value = null;
    if (list.value.length === 0) {
      executeDebugRequest();
      return;
    }

    formRef.value.validate().then(executeDebugRequest);
  };

  const initWithData = (data: FormItem[]) => {
    isShow.value = true;
    list.value = JSON.parse(JSON.stringify(data));
    formModel.value = data.reduce((obj: Record<string, any>, item: Record<string, any>) => {
      // eslint-disable-next-line no-param-reassign
      obj[item.raw_name] = item.field_category === 'time_range_select' ? item.time_range :  item.default_value;
      return obj;
    }, {});
  };
  // 关闭初始化数据
  const handleClose = () => {
    if (props.isSuccess) {
      return;
    }
    isShow.value = false;
    list.value = [];
    formModel.value = {};
    isErr.value = false;
    isNoSuccess.value = false;
    result.value = '';
    isDebug.value = false;
    isNOJson.value = false;
  };
  defineExpose<Exposes>({
    init(data: FormItem[]) {
      initWithData(data);
    },
  });

</script>

<style lang="postcss" scoped>
.info {
  padding: var(--bk-theme-space-16);

  .info-concent {
    display: flex;
    flex-direction: column;
    padding: var(--bk-theme-space-12);
    margin-top: var(--bk-theme-space-12);
    font-size: 12px;
    line-height: 20px;
    letter-spacing: 0;
    color: var(--bk-theme-text-default);
    background-color: var(--bk-theme-surface-subtle);

    .info-concent-item {
      display: flex;
      margin-bottom: var(--bk-theme-space-12);

      .info-concent-item-left {
        width: 60px;
        margin-right: var(--bk-theme-space-8);
        text-align: right;
      }

      .info-concent-item-value {
        word-break: break-all;
        white-space: normal;
        flex: 1;
        overflow-wrap: break-word;
      }
    }

  }
}

.title {
  padding-bottom: var(--bk-theme-space-12);
  font-size: 14px;
  font-weight: 700;
  line-height: 22px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);
}

.example {
  padding-top: var(--bk-theme-space-16);
}

.params {
  padding: var(--bk-theme-space-16);
}

.debug-block {
  flex: none;
}

.result-panel {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.json-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
}

.result {
  margin-top: var(--bk-theme-space-12);

  .json-result {
    padding: var(--bk-theme-space-16);
    margin: 0;
    font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
    font-size: 12px;
    line-height: 1.5;
    color: var(--bk-theme-text-default);
    word-break: break-word;
    word-wrap: break-word;
    overflow-wrap: break-word;
    white-space: pre-wrap;
    background-color: var(--bk-theme-surface-subtle);
    border-radius: var(--bk-theme-tag-radius);
  }
}

.err {
  height: 32px;
  padding-right: var(--bk-theme-space-12);
  padding-left: var(--bk-theme-space-12);
  margin-top: var(--bk-theme-space-4);
  line-height: 32px;background: var(--bk-theme-fill-danger);
  border-radius: var(--bk-theme-tag-radius);

  .alert {
    margin-right: var(--bk-theme-space-4);
    font-size: 14px;
    color: var(--bk-theme-color-danger-2);
  }
}

.data-structure {
  padding: var(--bk-theme-space-16);background: var(--bk-theme-surface-subtle);
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-tag-radius);

  .data-header {
    padding-bottom: var(--bk-theme-space-8);
    margin-bottom: var(--bk-theme-space-16);
    border-bottom: 1px solid var(--bk-theme-border-default);

    .tool-type {
      font-size: 14px;
      font-weight: 600;
      color: var(--bk-theme-text-strong);
    }
  }

  .data-content {
    .data-section {
      margin-bottom: var(--bk-theme-space-16);

      .section-title {
        padding-left: var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        font-size: 13px;
        font-weight: 600;
        color: var(--bk-theme-text-default);
        border-left: 3px solid var(--bk-theme-color-brand-2);
      }

      .data-row {
        display: flex;
        padding: var(--bk-theme-space-6) var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        background: white;
        border-radius: var(--bk-theme-tag-radius);
        align-items: flex-start;

        .label {
          min-width: 80px;
          font-size: 12px;
          font-weight: 500;
          color: var(--bk-theme-text-default);
        }

        .value {
          margin-left: var(--bk-theme-space-12);
          font-size: 12px;
          font-weight: 600;
          color: var(--bk-theme-text-strong);
        }

        .sql-code {
          padding: var(--bk-theme-space-4) var(--bk-theme-space-8);
          font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
          font-size: 11px;
          color: var(--bk-theme-text-strong);
          word-break: break-word;
          word-wrap: break-word;
          overflow-wrap: break-word;
          white-space: pre-wrap;
          background: var(--bk-theme-surface-muted);
          border-radius: var(--bk-theme-tag-radius);
          flex: 1;
        }
      }
    }

    .results-preview {
      .result-item {
        display: flex;
        padding: var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-8);
        background: white;
        border: 1px solid var(--bk-theme-border-default);
        border-radius: var(--bk-theme-tag-radius);
        align-items: flex-start;

        .result-index {
          min-width: 30px;
          margin-right: var(--bk-theme-space-8);
          font-size: 11px;
          font-weight: 500;
          color: var(--bk-theme-text-weak);
        }

        .result-content {
          margin: 0;
          font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
          font-size: 11px;
          color: var(--bk-theme-text-strong);
          word-break: break-word;
          word-wrap: break-word;
          overflow-wrap: break-word;
          white-space: pre-wrap;
          flex: 1;
        }
      }

      .more-results {
        padding: var(--bk-theme-space-8);
        font-size: 11px;
        color: var(--bk-theme-text-weak);
        text-align: center;
        background: var(--bk-theme-surface-muted);
        border-radius: var(--bk-theme-tag-radius);
      }
    }
  }
}

.no-data {
  padding: var(--bk-theme-space-32);
  font-size: 14px;
  color: var(--bk-theme-text-weak);
  text-align: center;background: var(--bk-theme-surface-subtle);
  border: 1px dashed var(--bk-theme-border-default);
  border-radius: var(--bk-theme-tag-radius);
}

.delete-fill-btn {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 1000;
  color: var(--bk-theme-border-strong);

  &:hover {
    color: var(--bk-theme-text-weak);
    cursor: pointer;
  }
}
</style>
<style lang="postcss">
.jv-push {
  .open {
    background-color: transparent;  /* 透明背景 */
  }
}

/*
  bk-sideslider 在内容高于视口时会给 .bk-modal-content 写死 height / overflow / scrollbar-gutter。
  高度一变，ResizeObserver 又按新高度重算，滚动开关来回翻转，JSON 区域就闪并且滚不下去。
  这里把调试侧栏锁成「标题以下剩余高度」，滚动只发生在 JSON 区域。
*/
.api-debug-sideslider .bk-modal-body {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.api-debug-sideslider .bk-modal-header,
.api-debug-sideslider .bk-modal-footer {
  flex: none;
}

.api-debug-sideslider .bk-modal-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  height: auto !important;
  max-height: none !important;
  min-height: 0;
  overflow: hidden !important;
  scrollbar-gutter: auto !important;
}

.api-debug-sideslider .bk-modal-content > div {
  display: flex !important;
  flex: 1 1 auto;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
}

.api-debug-sideslider .bk-sideslider-content {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}
</style>
