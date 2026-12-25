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
  <div
    ref="resultRootRef"
    class="api-search-result-root">
  <div v-if="!hasExecuteRequestError && toolExecuteData?.data?.status_code === 200 && groupData.length > 0">
    <!-- 使用动态组件，单分组用 div，多分组用 bk-card -->
    <component
      :is="(groupData.length === 1 && !isGrouping) ? 'div' : AuditCollapsePanel"
      v-for="(group, groupIndex) in groupData"
      :key="groupIndex"
      class="result-group"
      v-bind="{
        label: group.name,
        isActive: (group.kv_fields?.length || 0) + (group.table_fields?.length || 0) > 0,
        titleStyle: 'height:32px;line-height:32px;padding:0 16px;',
      }">
      <div
        class="card-content"
        :class="[groupData.length === 1 && !isGrouping ? 'single-content' : '']">
        <!-- KV 字段展示 -->
        <div
          v-if="group.kv_fields && group.kv_fields.length > 0"
          class="result-section">
          <div
            class="kv-columns"
            :style="kvGridStyle(group.kv_fields)">
            <div
              v-for="(kvFieldsChunk, chunkIndex) in columnChunks(group.kv_fields)"
              :key="chunkIndex"
              class="kv-column">
              <render-info-item
                v-for="(kvField, kvIndex) in kvFieldsChunk"
                :key="kvIndex"
                class="kv-field-item"
                :description="kvField.description"
                :label="kvField.display_name || kvField.raw_name"
                :label-width="84">
              <template v-if="getMappedValue(kvField) || hasDrillConfig(kvField)">
                <!-- 有字段映射或者有证据下探 -->
                <div style="display: flex; align-items: center; gap: 5px;">
                  <bk-popover
                    placement="top"
                    theme="black">
                    <span
                      :class="[
                        getMappedValue(kvField) ? 'tips' : '',
                      ]"
                      :style="{
                        color: hasDrillConfig(kvField) ? '#3a84ff' : '#313238',
                        cursor: hasDrillConfig(kvField) ? 'pointer' : 'default',
                      }"
                      @click.stop="hasDrillConfig(kvField) && handleKVFieldDownClick(kvField)">
                      {{ getMappedValue(kvField)?.name || kvField.resolvePathValue }}
                    </span>
                    <template #content>
                      <div>
                        <div v-if="getMappedValue(kvField)">
                          <span>{{ t('存储值: ') }}</span>
                          <span>{{ getMappedValue(kvField)?.key }}</span>
                          <br>
                          <span>{{ t('展示文本: ') }}</span>
                          <span>{{ getMappedValue(kvField)?.name }}</span>
                        </div>
                        <div
                          v-if="hasDrillConfig(kvField)"
                          :style="{
                            marginTop: getMappedValue(kvField) ? '8px' : '0',
                          }">
                          {{ t('点击查看此字段的证据下探') }}
                        </div>
                      </div>
                    </template>
                  </bk-popover>
                  <!-- 证据下探按钮 -->
                  <bk-popover
                    v-if="hasDrillConfig(kvField)"
                    placement="top"
                    theme="black">
                    <template #content>
                      <div>
                        <div
                          v-for="config in kvField.drill_config"
                          :key="config.tool.uid">
                          {{ config.drill_name || props.getToolNameAndType(config.tool.uid).name }}
                          <bk-button

                            style="margin-left: var(--bk-theme-space-8)"
                            text
                            theme="primary"
                            @click.stop="handleKVFieldDownClick(kvField, config.tool.uid)">
                            {{ t('去查看') }}
                            <audit-icon
                              class="mr-18"
                              type="jump-link" />
                          </bk-button>
                        </div>
                      </div>
                    </template>
                    <span
                      :style="{
                        padding: '1px 8px',
                        backgroundColor: '#cddffe',
                        borderRadius: '8px',
                        color: '#3a84ff',
                        cursor: 'pointer',
                      }"
                      @click.stop="handleKVFieldDownClick(kvField)">
                      {{ kvField.drill_config.length }}
                    </span>
                  </bk-popover>
                </div>
              </template>
              <!-- 没有字段映射或者没有证据下探 -->
              <span v-else>
                {{ kvField.resolvePathValue }}
              </span>
            </render-info-item>
            </div>
          </div>
        </div>

        <!-- Table 字段展示 -->
        <template v-if="group.table_fields.length > 0">
          <div
            v-if="group.kv_fields && group.kv_fields.length > 0"
            class="table-field-divider" />
          <div class="result-section">
            <div
              v-for="(tableField, tableIndex) in group.table_fields"
              :key="tableIndex"
              class="result-table-block">
              <div
                v-if="tableIndex > 0"
                class="table-field-divider is-inner" />
              <div
                v-if="tableField.display_name !== 'list' || tableField.raw_name !== 'list'"
                class="top-search-table-title">
              <span
                v-bk-tooltips="{
                  disabled: !tableField.description,
                  content: tableField.description
                }"
                :class="[tableField.description ? 'tips' : '']">
                {{ tableField.display_name || tableField.raw_name }}
              </span>
            </div>
            <div class="top-search-table">
              <primary-table
                v-if="tableReady"
                :key="key"
                align="left"
                bordered
                class="api-search-result-table"
                :columns="tableField.columns"
                :data="tableField.tableData"
                location="left"
                :max-height="tableMaxHeight"
                row-key="__uniqueId"
                table-layout="fixed"
                table-content-width="100%">
                <template #empty>
                  <bk-exception
                    :description="t('暂无数据')"
                    scene="part"
                    type="empty" />
                </template>
              </primary-table>
              <div class="pagination-wrapper api-result-pagination">
                <bk-pagination
                  v-model="tableField.pagination.current"
                  align="left"
                  :count="tableField.pagination.count"
                  :layout="['total', 'limit', 'list']"
                  :limit="tableField.pagination.limit"
                  :limit-list="tableField.pagination.limitList"
                  location="left"
                  @change="(current: any) => {
                    const page = typeof current === 'number' ? current :
                      (current?.current ?? tableField.pagination.current);
                    tableField.pagination.current = page;
                    handleGroupPaginationChange(groupIndex, tableIndex, page);
                  }"
                  @limit-change="(limit: number) => {
                    tableField.pagination.limit = limit;
                    tableField.pagination.current = 1;
                    handleGroupPaginationChange(groupIndex, tableIndex);
                  }" />
              </div>
            </div>
          </div>
          </div>
        </template>
      </div>
    </component>
  </div>
  <!-- 异步受理、进行中或仅文件结果由外层状态区和文件卡片展示，不当成查询失败或无数据 -->
  <template v-else-if="isExecutionEnvelope || hasResultFiles || hideStatus" />
  <!-- 未查询时显示空占位（请求失败走下方异常态，避免误显示暂无数据） -->
  <div v-else-if="!hasExecuteRequestError && (!toolExecuteData || Object.keys(toolExecuteData).length === 0)">
    <bk-exception
      class="exception-wrap-item exception-part"
      description="没有数据"
      scene="part"
      type="empty" />
  </div>
  <!-- 查询失败：外层 code≠0（含 403）或内层 status_code !== 200；主文案取后端 message -->
  <div v-else>
    <bk-exception
      :description="executeErrorDescription"
      :title="t('数据查询失败')"
      type="500">
      <!-- 场景管理员：最多展示 3 个可点企微，超出 +N 悬停看剩余 -->
      <div
        v-if="sceneManagers.length"
        class="scene-admin-list">
        <img
          alt=""
          class="admin-qw-icon"
          :src="qwIcon">
        <span class="admin-name">
          <span
            v-for="(user, userIndex) in visibleSceneManagers"
            :key="user"
            class="admin-name-item"
            @click="handleOpenUserWx(user)">
            <audit-user-display :user-id="user" />
            <span v-if="userIndex !== visibleSceneManagers.length - 1">、</span>
          </span>
        </span>
        <span
          v-if="sceneManagers.length > 3"
          v-bk-tooltips="{
            content: sceneManagers.slice(3).join('、'),
            placement: 'top',
            extCls: 'api-search-scene-admin-tips',
          }"
          class="admin-more">
          +{{ sceneManagers.length - 3 }}
        </span>
      </div>
    </bk-exception>
  </div>
  </div>
</template>

<script setup lang="tsx">
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  import _ from 'lodash';
  import { computed, nextTick, onBeforeUnmount, onMounted, type Ref, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import SceneManageService from '@service/scene-manage';
  import ToolManageService from '@service/tool-manage';

  import { getSceneSystemParams } from '@utils/assist/scene-system-params';

  import { PrimaryTable } from '@blueking/tdesign-ui';

  import type { OutputFields } from '@model/tool/tool-detail';
  import ToolDetailModel from '@model/tool/tool-detail';
  import type { ToolExecutePayload } from '@model/tool/tool-manage-types';

  import useRequest from '@hooks/use-request';

  import AuditCollapsePanel from '@components/audit-collapse-panel/index.vue';

  import RenderInfoItem from '@views/risk-manage/detail/components/render-info-item.vue';

  import { toEpochRange } from '@views/tools/tools-square/utils/time-range-value';
  import {
    getSearchItemDefaultValue,
    isEmptySearchValue,
  } from '@/views/tools/tools-square/utils/search-item-default';
  import { isParamRequired } from '@/views/tools/tools-square/utils/tool-url-params';
  import qwIcon from '@/images/qw.svg';

  interface Exposes {
    executeTool: () => void;
    toolExecuteData: any;
    isLoading: Ref<boolean>;
    setPreviewData: (data: unknown) => void;
    resetGroupData: () => void;
  }

  interface DrillDownItem {
    raw_name: string;
    display_name: string;
    description: string;
    drill_config: Array<{
      tool: {
        uid: string;
        version: number;
      };
      config: Array<{
        source_field: string;
        target_value_type: string;
        target_value: string;
        target_field_type?: string;
      }>;
      drill_name?: string;
    }>;
    enum_mappings: {
      collection_id: string;
      mappings: Array<{
        key: string;
        name: string;
      }>;
    };
  }

  interface GroupTableConfig {
    name: string;
    kv_fields: Array<{
      drill_config: DrillDownItem['drill_config'];
      enum_mappings: DrillDownItem['enum_mappings'];
      raw_name: string;
      display_name: string;
      description: string;
      path: string;
      resolvePathValue: unknown;
    }>;
    table_fields: Array<{
      raw_name: string;
      display_name: string;
      description: string;
      path: string;
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      columns: any[];
      tableContentWidth?: string;
      tableData: any[];
      pagination: {
        current: number;
        limit: number;
        count: number;
        limitList?: number[];
      };
      // 分页配置（启用分页且匹配到 pagination_config 时存在）
      paginationConfig?: {
        page_param_raw_name: string;
        page_size_param_raw_name: string;
        total_path: string;
      };
    }>;
  }

  interface SearchItem {
    value: any;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    default_value?: unknown;
  }

  interface Props {
    uid: string;
    toolDetails: ToolDetailModel;
    searchList: SearchItem[];
    getToolNameAndType: (uid: string) => { name: string, type: string };
    riskToolParams?: Record<string, any>;
    previewData?: unknown;
    hasResultFiles?: boolean;
    /** 广场页由外层状态卡展示空结果和失败，这里只画字段 */
    hideStatus?: boolean;
  }

  interface Emits {
    (e: 'handleFieldDownClick', item: OutputFields, data: Record<any, any>, uid?: string): void;
    (e: 'executed', payload: { ok: boolean; data: unknown; errorMessage: string }): void;
    (e: 'display-change', hasFields: boolean): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    remotePagination: false,
    riskToolParams: () => ({}),
    previewData: undefined,
    hasResultFiles: false,
    hideStatus: false,
  });
  const emit = defineEmits<Emits>();

  const { t } = useI18n();

  const groupData = ref<GroupTableConfig[]>([]);
  watch(groupData, (groups) => {
    emit('display-change', groups.length > 0);
  });

  const COLUMN_MIN_WIDTH = 200;

  // 外层表格 100%。列只保留最小宽度，不把空态或列宽写成超出表格的具体宽度。
  const fillResultColumnWidths = () => {
    groupData.value.forEach((group) => {
      group.table_fields.forEach((field) => {
        field.tableContentWidth = '100%';
        field.columns = field.columns.map((column: any) => {
          const next = { ...column, minWidth: COLUMN_MIN_WIDTH };
          delete next.width;
          return next;
        });
      });
    });
  };

  const key = ref(0);
  // bk-table 渲染门闸：只有当 groupData 的 pagination.count 等数据全部填充完毕后才允许挂载，
  // 否则 bk-table 在 count=0/中间值时挂载，分页器会用初值快照，后续更新不再生效。
  const tableReady = ref(false);


  const resultRootRef = ref<HTMLElement | null>(null);
  const tableMaxHeight = ref('360px');

  const updateTableMaxHeight = () => {
    const root = resultRootRef.value;
    const table = root?.querySelector('.api-search-result-table');
    if (!(table instanceof HTMLElement)) return;
    const scrollParent = root?.closest('.panel-content') || root?.closest('#scroll-dialog-content');
    const parentRect = scrollParent instanceof HTMLElement
      ? scrollParent.getBoundingClientRect()
      : { top: 0, bottom: window.innerHeight };
    const tableTop = Math.max(table.getBoundingClientRect().top, parentRect.top);
    const pagination = root?.querySelector('.api-result-pagination');
    const paginationHeight = pagination instanceof HTMLElement ? pagination.offsetHeight : 48;
    const next = Math.floor(parentRect.bottom - tableTop - paginationHeight - 16);
    tableMaxHeight.value = `${Math.max(next, 200)}px`;
  };

  const scheduleTableMaxHeight = () => {
    nextTick(() => {
      updateTableMaxHeight();
    });
  };

  onMounted(() => {
    window.addEventListener('resize', scheduleTableMaxHeight);
    scheduleTableMaxHeight();
  });

  onBeforeUnmount(() => {
    window.removeEventListener('resize', scheduleTableMaxHeight);
  });

  watch([groupData, tableReady], () => {
    scheduleTableMaxHeight();
  });

  const sceneManagers = ref<string[]>([]);

  const {
    run: fetchSceneList,
  } = useRequest(SceneManageService.fetchSceneAll, {
    defaultValue: [],
    manual: true,
  });

  const resolveSceneIdForManagers = () => {
    const params = getSceneSystemParams();
    if (params.scope_type === 'scene' && params.scope_id) {
      return String(params.scope_id);
    }
    const toolSceneId = props.toolDetails?.config?.property?.scene_id;
    return toolSceneId != null && toolSceneId !== '' ? String(toolSceneId) : '';
  };

  const loadSceneManagers = () => {
    const sceneId = resolveSceneIdForManagers();
    if (!sceneId) {
      sceneManagers.value = [];
      return;
    }
    fetchSceneList({ status: 'enabled' }).then((list) => {
      const scene = (list || []).find(item => String(item.scene_id) === sceneId);
      sceneManagers.value = (scene?.managers || []).filter(Boolean);
    });
  };

  // 失败态联系人：场景管理员；最多展示 3 个（与场景落地页 / AI 检索一致）
  const visibleSceneManagers = computed(() => sceneManagers.value.slice(0, 3));

  const isGrouping = computed(() => props.toolDetails.config.output_config?.enable_grouping);

  // 获取工具执行结果；catchError 跳过全局 toast / 权限弹窗，由结果区展示 message（401 仍全局跳转登录）
  const {
    loading: isLoading,
    data: toolExecuteData,
    error: hasExecuteRequestError,
    errorMessage: executeRequestErrorMessage,
    run: fetchToolsExecute,
  } = useRequest(
    (params: ToolExecutePayload) => ToolManageService.fetchToolsExecute(params, { catchError: true }),
    {
      defaultValue: {},
      onSuccess(data) {
        emit('executed', { ok: true, data, errorMessage: '' });
      },
      onFinally() {
        if (hasExecuteRequestError.value) {
          emit('executed', {
            ok: false,
            data: null,
            errorMessage: executeRequestErrorMessage.value || '分析失败',
          });
        }
      },
    },
  );

  // 平台 HTTP 错误仍用请求错误文案。三方失败包在 code=0 里，优先外层 message，不用内层原文。
  const executeErrorDescription = computed(() => {
    if (hasExecuteRequestError.value) {
      const requestMessage = executeRequestErrorMessage.value;
      if (typeof requestMessage === 'string' && requestMessage.trim()) {
        return requestMessage;
      }
    }
    const outerMessage = toolExecuteData.value?.message;
    if (typeof outerMessage === 'string' && outerMessage.trim()) {
      return outerMessage;
    }
    const dataMessage = toolExecuteData.value?.data?.message;
    if (typeof dataMessage === 'string' && dataMessage.trim()) {
      return dataMessage;
    }
    return t('工具执行失败，请联系场景管理员处理');
  });

  watch(
    () => [
      hasExecuteRequestError.value,
      toolExecuteData.value?.data?.status_code,
      props.toolDetails?.config?.property?.scene_id,
    ],
    ([requestError, statusCode]) => {
      if (requestError || (statusCode != null && statusCode !== 200)) {
        loadSceneManagers();
      }
    },
  );

  watch(hasExecuteRequestError, (isError) => {
    if (isError) {
      groupData.value = [];
    }
  });

  // 异步执行回包没有同步查询的 status_code。受理、处理中和仅文件成功都不是「数据查询失败」。
  const isExecutionEnvelope = computed(() => {
    const body = toolExecuteData.value?.data;
    if (!body || typeof body !== 'object' || body.status_code != null) return false;
    return body.response_mode === 'async' || Boolean(body.execution_id);
  });

  // 格式化工具变量值
  const formatToolVariableValue = (item: SearchItem) => {
    const resolvedValue = isEmptySearchValue(item.value)
      ? getSearchItemDefaultValue(item)
      : item.value;

    // 人员选择器转字符串
    if (item.field_category === 'single_person_select') {
      const one = Array.isArray(resolvedValue) ? (resolvedValue.find(Boolean) || '') : resolvedValue;
      const text = String(one || '').split(',')[0].trim();
      return !isParamRequired(item.required) && text === '' ? null : text;
    }
    if (item.field_category === 'person_select') {
      let strValue = '';
      if (Array.isArray(resolvedValue) && resolvedValue.length > 0) {
        strValue = resolvedValue.join(',');
      } else if (typeof resolvedValue === 'string') {
        strValue = resolvedValue;
      }
      // 非必填且为空，返回 null
      return !isParamRequired(item.required) && strValue === '' ? null : strValue;
    }
    // 没选时间时提交空字符串。空数组或 null 会被接口判成 invalid data
    if (item.field_category === 'time_range_select') {
      return toEpochRange(resolvedValue) || '';
    }
    if (item.field_category === 'time_select' || item.field_category === 'time-picker') {
      return isEmptySearchValue(resolvedValue) ? '' : resolvedValue;
    }
    // 非必填且值为空，返回 null
    if (!isParamRequired(item.required) && isEmptySearchValue(resolvedValue)) {
      return null;
    }
    return resolvedValue;
  };

  const collectPaginationVariables = (): Array<{ raw_name: string; value: any }> => {
    const result: Array<{ raw_name: string; value: any }> = [];
    const seen = new Set<string>();

    const enablePagination = !!props.toolDetails?.config?.output_config?.enable_pagination;
    const paginationConfigs = Array.isArray(props.toolDetails?.config?.output_config?.pagination_config)
      ? props.toolDetails!.config!.output_config!.pagination_config!
      : [];
    if (!enablePagination || paginationConfigs.length === 0) return result;

    const findRuntimePagination = (cfg: any) => {
      const listRawName = cfg?.list_field?.raw_name || '';
      const listJsonPath = cfg?.list_field?.json_path || '';
      const candidates: Array<{ current: number; limit: number; raw_name: string; path: string }> = [];
      groupData.value.forEach((group) => {
        group.table_fields.forEach((tf) => {
          if (tf.paginationConfig) {
            candidates.push({
              current: tf.pagination.current,
              limit: tf.pagination.limit,
              raw_name: tf.raw_name,
              path: tf.path,
            });
          }
        });
      });
      let hit = candidates.find(c => listRawName && c.raw_name === listRawName);
      if (!hit && listJsonPath) {
        hit = candidates.find(c => c.path === listJsonPath);
      }
      if (!hit && paginationConfigs.length === 1 && candidates.length === 1) {
        [hit] = candidates;
      }
      return hit ? { current: hit.current, limit: hit.limit } : null;
    };

    paginationConfigs.forEach((cfg: any) => {
      if (!cfg) return;
      const runtime = findRuntimePagination(cfg);
      const pageVal = runtime ? runtime.current : (cfg.default_page ?? 1);
      const sizeVal = runtime ? runtime.limit : (cfg.default_page_size ?? 10);

      const pageRawName: string = cfg?.page_param?.raw_name || '';
      const sizeRawName: string = cfg?.page_size_param?.raw_name || '';

      if (pageRawName && !seen.has(pageRawName)) {
        result.push({ raw_name: pageRawName, value: pageVal });
        seen.add(pageRawName);
      }
      if (sizeRawName && !seen.has(sizeRawName)) {
        result.push({ raw_name: sizeRawName, value: sizeVal });
        seen.add(sizeRawName);
      }
    });

    return result;
  };

  // 执行工具（使用 toolDetails.uid 作为真实工具uid来调用后端API）
  // 后端分页：page/page_size 由前端通过 tool_variables 注入，后端按工具配置渲染到下游 API 的 query/path/body
  // 点查询/分析记一条历史；翻页只改分页变量，record_history 为 false
  const executeTool = (
    paginationParams?: Array<{ raw_name: string; value: any }>,
    recordHistory = true,
  ) => {
    if (props.previewData) return;
    const toolVariables = props.searchList.map(item => ({
      raw_name: item.raw_name,
      value: formatToolVariableValue(item),
    })).filter(item => item.value !== null && item.value !== undefined);

    // 合入分页参数：优先使用显式传入的；否则从当前 groupData 自动收集（首次查询用配置默认值）
    const finalPaginationParams = paginationParams && paginationParams.length > 0
      ? paginationParams
      : collectPaginationVariables();

    if (finalPaginationParams.length > 0) {
      const existedNames = new Set(toolVariables.map(v => v.raw_name));
      finalPaginationParams.forEach((param) => {
        // 避免与 input_variable 重名时重复推入（后端已校验重名，此处以 input_variable 为准）
        if (existedNames.has(param.raw_name)) return;
        toolVariables.push({
          raw_name: param.raw_name,
          value: param.value,
        });
      });
    }

    const scope = getSceneSystemParams();
    const hasRiskContext = !!(props.riskToolParams && Object.keys(props.riskToolParams).length > 0);
    fetchToolsExecute({
      uid: props.toolDetails?.uid || props.uid,
      ...(hasRiskContext ? {} : {
        scope_type: scope.scope_type,
        scope_id: scope.scope_id,
        record_history: recordHistory,
      }),
      params: {
        tool_variables: toolVariables,
      },
      ...(hasRiskContext ? props.riskToolParams : {}),
    }).catch(() => {
      // 错误已由 useRequest 写入 error/errorMessage，结果区展示，避免未处理的 Promise 拒绝
    });
  };

  defineExpose<Exposes>({
    executeTool,
    toolExecuteData,
    isLoading,
    resetGroupData: () => {
      groupData.value = [];
      toolExecuteData.value = {};
      hasExecuteRequestError.value = false;
      executeRequestErrorMessage.value = '';
    },
    setPreviewData: (data: unknown) => {
      hasExecuteRequestError.value = false;
      executeRequestErrorMessage.value = '';
      toolExecuteData.value = data;
    },
  });

  const kvColumnCount = (fields: any[]) => Math.min(3, Math.max(1, fields.length));

  const columnChunks = (fields: any[]) => {
    const columnCount = kvColumnCount(fields);
    const chunks: any[][] = Array.from({ length: columnCount }, () => []);
    const baseSize = Math.floor(fields.length / columnCount);
    const extra = fields.length % columnCount;
    let offset = 0;
    for (let columnIndex = 0; columnIndex < columnCount; columnIndex += 1) {
      const size = baseSize + (columnIndex < extra ? 1 : 0);
      chunks[columnIndex] = fields.slice(offset, offset + size);
      offset += size;
    }
    return chunks;
  };

  const kvGridStyle = (fields: any[]) => ({
    gridTemplateColumns: `repeat(${kvColumnCount(fields)}, minmax(0, 1fr))`,
  });

  // KV 字段辅助函数
  const getMappedValue = (kvField: GroupTableConfig['kv_fields'][0]) => {
    const rawVal = kvField.resolvePathValue;
    const mappings = kvField.enum_mappings?.mappings;
    if (Array.isArray(mappings) && mappings.length) {
      return mappings.find((m: any) => String(m.key) === String(rawVal));
    }
    return undefined;
  };

  const hasDrillConfig = (kvField: GroupTableConfig['kv_fields'][0]) => kvField.drill_config
    && Array.isArray(kvField.drill_config)
    && kvField.drill_config.length > 0
    && kvField.drill_config.some((config: any) => config.tool?.uid);

  const handleOpenUserWx = (username: string) => {
    const link = document.createElement('a');
    link.href = `wxwork://message/?username=${username}`;
    link.click();
  };

  // 记录用户主动翻页/切条数的意图（用独立变量，不依赖响应式对象引用）
  const pendingPageMap = new Map<string, { current?: number; limit?: number }>();
  let isUserPaginating = false;

  // bk-pagination 翻页/切条数后触发请求
  const handleGroupPaginationChange = (groupIndex: number, tableIndex: number, targetPage?: number) => {
    const tf = groupData.value[groupIndex]?.table_fields[tableIndex];
    if (!tf?.paginationConfig) return;
    // 直接从参数或最新状态记录用户意图
    const key = `${groupIndex}-${tableIndex}-${tf.raw_name}`;
    pendingPageMap.set(key, {
      current: targetPage ?? tf.pagination.current,
      limit: tf.pagination.limit,
    });
    isUserPaginating = true;
    executeTool(undefined, false);
  };

  // 根据 json_path 提取数据
  const extractDataByPath = (data: any, path: string): any => {
    if (!path || !data) return null;

    // 去掉路径中的下标，如 [1]、[26] 等
    const cleanPath = path.replace(/\[\d+\]/g, '');

    // 根据 . 分割路径，一层一层获取数据
    const pathParts = cleanPath.split('.').filter(part => part.length > 0);
    let result = data;

    for (const part of pathParts) {
      if (result === null || result === undefined) {
        return null;
      }
      result = result[part];
    }

    // 如果是字符串，去掉两边的引号（双引号或单引号）
    if (typeof result === 'string') {
      result = result.replace(/^["']|["']$/g, '');
    }

    return result;
  };

  const deepFindNumberByKey = (data: any, key: string, maxDepth = 6): number | null => {
    if (!data || !key) return null;
    const visited = new WeakSet<object>();
    const stack: Array<{ node: any; depth: number }> = [{ node: data, depth: 0 }];
    while (stack.length > 0) {
      const { node, depth } = stack.pop()!;
      if (!node || typeof node !== 'object' || depth > maxDepth) continue;
      if (visited.has(node)) continue;
      visited.add(node);
      if (Array.isArray(node)) {
        for (const item of node) {
          if (item && typeof item === 'object') {
            stack.push({ node: item, depth: depth + 1 });
          }
        }
        continue;
      }
      if (Object.prototype.hasOwnProperty.call(node, key)) {
        const v = node[key];
        if (typeof v === 'number' && Number.isFinite(v)) return v;
        if (typeof v === 'string' && v !== '' && Number.isFinite(Number(v))) return Number(v);
      }
      Object.values(node).forEach((v) => {
        if (v && typeof v === 'object') {
          stack.push({ node: v, depth: depth + 1 });
        }
      });
    }
    return null;
  };

  const handleKVFieldDownClick = (kvField: GroupTableConfig['kv_fields'][0], uid?: string) => {
    emit('handleFieldDownClick', kvField as OutputFields, toolExecuteData.value?.data.result, uid);
  };

  const handleFieldDownClick = (item: OutputFields, data: Record<any, any>, uid?: string) => {
    const newItem = _.cloneDeep(item);
    // 把item中的drill_config.config.target_value作为json_path只保留最后一级，因为已经是对应表格数据
    newItem.drill_config.forEach((config: any) => {
      config.config.forEach((configItem: any) => {
        // eslint-disable-next-line no-param-reassign
        configItem.target_value = typeof configItem.target_value === 'string' ? configItem.target_value.split('.').pop() || '' : configItem.target_value;
      });
    });
    emit('handleFieldDownClick', newItem, data, uid);
  };

  // 创建 groupData
  const createGroupData = (data: ToolDetailModel): GroupTableConfig[] => {
    if (!data.config.output_config || !Array.isArray(data.config.output_config.groups)) {
      return [{
        name: '',
        kv_fields: [],
        table_fields: [],
      }];
    }

    const outputConfig = data.config.output_config;
    const enablePagination = !!outputConfig.enable_pagination;
    const paginationConfigs = Array.isArray(outputConfig.pagination_config)
      ? outputConfig.pagination_config
      : [];

    const findPaginationConfig = (field: any) => {
      if (!enablePagination) return undefined;
      const fieldRawName = field?.raw_name;
      const fieldPath = field?.json_path;
      let matched = paginationConfigs.find((p: any) => p?.list_field?.raw_name === fieldRawName);
      if (!matched && fieldPath) {
        matched = paginationConfigs.find((p: any) => p?.list_field?.json_path === fieldPath);
      }
      // 如果配置里只有一个分页项且 groups 内只有一个 table 字段，直接关联以兜底
      if (!matched && paginationConfigs.length === 1) {
        const tableFieldsCount = (outputConfig.groups || []).reduce((acc: number, g: any) => {
          const cnt = (g.output_fields || []).filter((f: any) => f?.field_config?.field_type === 'table').length;
          return acc + cnt;
        }, 0);
        if (tableFieldsCount === 1) {
          [matched] = paginationConfigs;
        }
      }
      return matched;
    };

    return outputConfig.groups.map((group: any) => {
      const kvFields: GroupTableConfig['kv_fields'] = [];
      const tableFields: GroupTableConfig['table_fields'] = [];

      // 遍历每个 output_field，根据 field_config.field_type 分类
      (group.output_fields || []).forEach((field: any) => {
        const fieldConfig = field.field_config || {};
        const fieldType = fieldConfig.field_type;

        if (fieldType === 'kv') {
          // KV 模式：放入 kv_fields
          kvFields.push({
            raw_name: field.raw_name,
            enum_mappings: field.enum_mappings,
            drill_config: field.drill_config,
            display_name: field.display_name || field.raw_name,
            description: field.description || '',
            path: field.json_path || '',
            resolvePathValue: '', // 根据path解析的值
          });
        } else if (fieldType === 'table' && Array.isArray(fieldConfig.output_fields)) {
          // Table 模式：用 field_config.output_fields 生成 columns
          const tableColumns = fieldConfig.output_fields.map((item: OutputFields) => ({
            colKey: item.raw_name,
            title: () => (
              <span
                class={item.description ? 'tips' : ''}
                v-bk-tooltips={{
                  disabled: !item.description,
                  content: item.description,
                }}>
                {item.display_name || item.raw_name}
              </span>
            ),
            minWidth: COLUMN_MIN_WIDTH,
            ellipsis: true,
            cell: (_h: any, { row }: any) => {
              if (!row) {
                return '--';
              }
              // 将值转换为可渲染的字符串
              const toDisplayString = (val: any): string => {
                if (val === null || val === undefined) return '--';
                if (typeof val === 'object') return JSON.stringify(val);
                return String(val);
              };

              const rawVal = row[item.raw_name];
              const rawValStr = toDisplayString(rawVal);
              // 如果有enum映射，优先用映射的name
              const mappings = item.enum_mappings?.mappings;
              const mapped = Array.isArray(mappings) && mappings.length
                ? mappings.find((m: any) => String(m.key) === String(rawVal))
                : undefined;
              // display 始终是字符串，可以安全渲染
              const display = mapped ? toDisplayString(mapped.name) : rawValStr;
              const drills = Array.isArray(item.drill_config) ? item.drill_config : [];
              if (drills.length === 0 || (drills.length === 1 && !drills[0]?.tool?.uid)) {
                // 普通单元格
                return <span
                  v-bk-tooltips={{
                    content: t('映射对象', {
                      key: mapped?.key,
                      name: mapped?.name,
                    }),
                    disabled: !mapped,
                  }}
                  style={{
                    cursor: 'pointer',
                  }}
                  class={{ tips: mapped }}
                >
                  {display}
                </span>;
              }
              // 可下钻的列，显示按钮
              return (
                <div>
                  <bk-popover
                    placement="top"
                    theme="black"
                    v-slots={{
                      content: () => (
                        <>

                          {
                            mapped && (
                              <>
                                <span>
                                  { t('存储值: ') }
                                </span>
                                <span>
                                  { mapped?.key }
                                </span>
                                <br />
                                <span>
                                  { t('展示文本: ') }
                                </span>
                                <span>
                                  { mapped?.name }
                                </span>
                              </>
                            )
                          }
                          <div style={{
                            marginTop: '8px',
                          }}>
                            { t('点击查看此字段的证据下探') }
                          </div>
                        </>
                      ),
                    }}>
                    <span
                      style={{
                        cursor: 'pointer',
                        color: '#3a84ff',
                      }}
                      class={{ tips: mapped }}
                      onClick={(e: any) => {
                        e.stopPropagation(); // 阻止事件冒泡
                        handleFieldDownClick(item, row);
                      }}>
                      {display}
                    </span>
                  </bk-popover>
                  <bk-popover
                    placement="top"
                    theme="black"
                    v-slots={{
                      content: () => (
                        <div>
                          {drills.map(config => (
                            <div key={config.tool.uid}>
                              {config.drill_name || props.getToolNameAndType(config.tool.uid).name}
                              <bk-button
                                class="ml8"
                                theme="primary"
                                text
                                onClick={(e: any) => {
                                  e.stopPropagation(); // 阻止事件冒泡
                                  handleFieldDownClick(item, row, config.tool.uid);
                                }}>
                                {t('去查看')}
                                <audit-icon
                                  class="mr-18"
                                  type="jump-link" />
                              </bk-button>
                            </div>
                          ))}
                        </div>
                      ),
                    }}>
                    <span style={{
                      padding: '1px 8px',
                      backgroundColor: '#cddffe',
                      borderRadius: '8px',
                      marginLeft: '5px',
                      color: '#3a84ff',
                      cursor: 'pointer',
                    }}
                    onClick={(e: any) => {
                      e.stopPropagation(); // 阻止事件冒泡
                      handleFieldDownClick(item, row);
                    }}>
                      {drills.length}
                    </span>
                  </bk-popover>
                </div>
              );
            },
          }));

          const matchedPaginationConfig = findPaginationConfig(field);
          const initialLimit = matchedPaginationConfig?.default_page_size ?? 10;
          const initialCurrent = matchedPaginationConfig?.default_page ?? 1;
          // bk-pagination 分页配置：保证默认值在 limitList 内
          const baseLimitList = [10, 20, 50, 100, 200, 500, 1000];
          const limitList = baseLimitList.includes(initialLimit)
            ? baseLimitList
            : [...baseLimitList, initialLimit].sort((a, b) => a - b);

          tableFields.push({
            raw_name: field.raw_name,
            display_name: field.display_name || field.raw_name,
            description: field.description || '',
            path: field.json_path || '',
            columns: tableColumns,
            tableData: [],
            pagination: {
              current: initialCurrent,
              limit: initialLimit,
              count: 0,
              limitList,
            },
            paginationConfig: matchedPaginationConfig
              ? {
                page_param_raw_name: matchedPaginationConfig.page_param?.raw_name || '',
                page_size_param_raw_name: matchedPaginationConfig.page_size_param?.raw_name || '',
                total_path: matchedPaginationConfig.total_field?.json_path || '',
              }
              : undefined,
          });
        }
      });

      return {
        name: group.name,
        kv_fields: kvFields,
        table_fields: tableFields,
      };
    });
  };

  // 监听 toolExecuteData 变化，初始化并更新 groupData
  watch(() => toolExecuteData.value, (data) => {
    // 如果数据为空或无效，清空 groupData 并返回
    if (!data || !data.data) {
      groupData.value = [];
      return;
    }

    // 如果是用户主动翻页/切条数触发的请求（pendingPageMap 有记录），
    // 则只更新数据，不重建 groupData 结构（保留分页状态和 DOM 实例）
    if (isUserPaginating && pendingPageMap.size > 0 && groupData.value.length > 0) {
      isUserPaginating = false;
      nextTick(() => {
        if (!data.data?.result) return;
        const { result } = data.data;
        // 只更新数据，不动分页状态
        groupData.value.forEach((group) => {
          group.kv_fields.forEach((kvField) => {
            // eslint-disable-next-line no-param-reassign
            kvField.resolvePathValue = extractDataByPath(result, kvField.path) === null
              || extractDataByPath(result, kvField.path) === undefined ? '--'
              : extractDataByPath(result, kvField.path);
          });
          group.table_fields.forEach((tableField) => {
            const tableData = extractDataByPath(result, tableField.path);
            let finalTableData: any[] = [];
            if (Array.isArray(tableData)) {
              finalTableData = tableData.map((item, index) => ({
                ...item,
                __uniqueId: index + 1,
              }));
            } else if (tableData) {
              finalTableData = [{ ...tableData, __uniqueId: 1 }];
            }
            // eslint-disable-next-line no-param-reassign
            tableField.tableData = finalTableData;

            // 更新 total（同原有逻辑）
            const enablePagination = !!props.toolDetails?.config?.output_config?.enable_pagination;
            const paginationConfigs = props.toolDetails?.config?.output_config?.pagination_config || [];
            const totalPathCandidates: string[] = [];
            if (tableField.paginationConfig?.total_path) {
              totalPathCandidates.push(tableField.paginationConfig.total_path);
            }
            if (enablePagination) {
              paginationConfigs.forEach((cfg: any) => {
                const p = cfg?.total_field?.json_path;
                if (p && !totalPathCandidates.includes(p)) totalPathCandidates.push(p);
              });
            }
            let resolved: any;
            const tryRoots = [result, data.data, data];
            for (const path of totalPathCandidates) {
              for (const root of tryRoots) {
                const v = extractDataByPath(root, path);
                if (v !== null && v !== undefined) {
                  resolved = v; break;
                }
              }
              if (resolved !== undefined) break;
            }

            if (resolved === undefined && totalPathCandidates.length > 0) {
              const keys = totalPathCandidates
                .map((p: string) => (p.split('.').pop() || '').trim())
                .filter(Boolean);
              for (const k of keys) {
                const v = deepFindNumberByKey(result, k);
                if (v !== null) {
                  resolved = v; break;
                }
              }
            }
            const totalNum = Number(resolved);
            if (Number.isFinite(totalNum) && totalNum >= 0) {
              // eslint-disable-next-line no-param-reassign
              tableField.pagination.count = Math.max(totalNum, tableField.tableData.length);
            } else {
              // eslint-disable-next-line no-param-reassign
              tableField.pagination.count = tableField.tableData.length;
            }
          });
        });
        key.value += 1;
        tableReady.value = true;
        emit('display-change', groupData.value.length > 0);
      });
      return; // 翻页请求：增量更新完毕，不执行后续的完整重建逻辑
    }

    // 首次加载或非翻页请求：完整重建 groupData
    isUserPaginating = false;
    const previousPaginationState = new Map<string, { current: number; limit: number }>();
    groupData.value.forEach((group, gIdx) => {
      group.table_fields.forEach((tf, tIdx) => {
        if (tf.paginationConfig) {
          previousPaginationState.set(`${gIdx}-${tIdx}-${tf.raw_name}`, {
            current: tf.pagination.current,
            limit: tf.pagination.limit,
          });
        }
      });
    });
    tableReady.value = false;
    groupData.value = createGroupData(props.toolDetails);
    fillResultColumnWidths();

    // 还原用户已调整的后端分页状态（优先级：pendingPageMap > previousPaginationState > 默认值）
    groupData.value.forEach((group, gIdx) => {
      group.table_fields.forEach((tf, tIdx) => {
        if (!tf.paginationConfig) return;
        const key = `${gIdx}-${tIdx}-${tf.raw_name}`;
        // 1. 优先使用用户最近一次翻页/切条数的意图
        const pending = pendingPageMap.get(key);
        if (pending) {
          // eslint-disable-next-line no-param-reassign
          if (pending.current !== undefined) tf.pagination.current = pending.current;
          // eslint-disable-next-line no-param-reassign
          if (pending.limit !== undefined) tf.pagination.limit = pending.limit;
          return; // 已恢复，跳过后续逻辑
        }
        // 2. 其次使用上一次的状态
        const prev = previousPaginationState.get(key);
        if (prev) {
          // eslint-disable-next-line no-param-reassign
          tf.pagination.current = prev.current;
          // eslint-disable-next-line no-param-reassign
          tf.pagination.limit = prev.limit;
        }
      });
    });

    // 异步更新 groupData，填充数据
    nextTick(() => {
      if (data.data.status_code === 200 && data.data.result) {
        const { result } = data.data;
        // 更新每个 group 的 table_fields 数据
        groupData.value.forEach((group) => {
          group.kv_fields.forEach((kvField) => {
            // eslint-disable-next-line no-param-reassign
            kvField.resolvePathValue = extractDataByPath(result, kvField.path) === null
              || extractDataByPath(result, kvField.path) === undefined ? '--'
              : extractDataByPath(result, kvField.path);
          });
          group.table_fields.forEach((tableField) => {
            const tableData = extractDataByPath(result, tableField.path);
            let finalTableData: any[] = [];
            let count = 0;
            if (Array.isArray(tableData)) {
              // 为每条数据添加自增 id
              finalTableData = tableData.map((item, index) => ({
                ...item,
                __uniqueId: index + 1,
              }));
              count = tableData.length;
            } else if (tableData) {
              finalTableData = [{
                ...tableData,
                __uniqueId: 1,
              }];
              count = 1;
            }
            // eslint-disable-next-line no-param-reassign
            tableField.tableData = finalTableData;

            const enablePagination = !!props.toolDetails?.config?.output_config?.enable_pagination;
            const paginationConfigs = props.toolDetails?.config?.output_config?.pagination_config || [];

            const totalPathCandidates: string[] = [];
            if (tableField.paginationConfig?.total_path) {
              totalPathCandidates.push(tableField.paginationConfig.total_path);
            }
            if (enablePagination) {
              paginationConfigs.forEach((cfg: any) => {
                const p = cfg?.total_field?.json_path;
                if (p && !totalPathCandidates.includes(p)) totalPathCandidates.push(p);
              });
            }

            // 1) 路径精确匹配（含双根尝试，兼容历史/异常配置）
            let resolved: any;
            const tryRoots = [result, data.data, data];
            for (const path of totalPathCandidates) {
              for (const root of tryRoots) {
                const v = extractDataByPath(root, path);
                if (v !== null && v !== undefined) {
                  resolved = v;
                  break;
                }
              }
              if (resolved !== undefined) break;
            }

            // 2) 兜底：根据路径最后一段（如 'total'）在响应里全局深搜
            if (resolved === undefined && totalPathCandidates.length > 0) {
              const keys = totalPathCandidates
                .map(p => (p.split('.').pop() || '').trim())
                .filter(Boolean);
              for (const k of keys) {
                const v = deepFindNumberByKey(result, k);
                if (v !== null) {
                  resolved = v;
                  // eslint-disable-next-line no-console
                  console.warn(
                    `[api-search-result] total 路径精确匹配失败，已通过深搜 key='${k}' 兜底为 ${v}`,
                    { totalPathCandidates, sampleResult: result },
                  );
                  break;
                }
              }
            }

            const totalNum = Number(resolved);
            if (Number.isFinite(totalNum) && totalNum >= 0) {
              // 取后端返回的 total 和当前页实际数据量的较大值（防止 total 不准确）
              // eslint-disable-next-line no-param-reassign
              tableField.pagination.count = Math.max(totalNum, tableField.tableData.length);
              return;
            }

            if (enablePagination) {
              // eslint-disable-next-line no-console
              console.warn(
                '[api-search-result] 分页 total 解析失败，请检查工具"数据总条数字段"配置是否与运行时响应结构一致',
                { totalPathCandidates, sampleResult: result },
              );
            }
            // 兜底：使用当前页返回的数据条数
            // eslint-disable-next-line no-param-reassign
            tableField.pagination.count = count;
          });
        });

        key.value += 1;
        tableReady.value = true;
      } else {
        // 没有有效结果时也要恢复 tableReady，让空状态/错误占位能正常显示后续重试结果
        tableReady.value = true;
      }
    });
  });

  watch(() => props.previewData, (data) => {
    if (data) toolExecuteData.value = data;
  }, { immediate: true });

  watch(() => props.toolDetails?.config?.output_config, () => {
    const data = toolExecuteData.value;
    if (!data?.data) return;
    toolExecuteData.value = { ...data };
  });
</script>

<style scoped lang="postcss">
/* stylelint-disable */
.scene-admin-list {
  display: inline-flex;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: var(--bk-theme-space-6);
  justify-content: center;
  margin-top: var(--bk-theme-space-4);

  .admin-qw-icon {
    display: inline-block;
    width: 18px;
    height: 18px;
    vertical-align: text-bottom;
  }

  .admin-name {
    font-size: 14px;
    line-height: 22px;
    color: #3a84ff;
  }

  .admin-name-item {
    cursor: pointer;
  }

  .admin-more {
    font-size: 14px;
    line-height: 22px;
    color: var(--bk-theme-text-weak);
    text-decoration: underline;
    text-decoration-style: dashed;
    text-underline-offset: 2px;
    cursor: pointer;
  }
}

:deep(.api-search-result-table.t-table),
:deep(.api-search-result-table table) {
  width: 100%;
}

:deep(.api-search-result-table .t-table__empty) {
  display: flex;
  align-items: center;
  justify-content: center;
}

:deep(.collapse-panel) {
  border: 0 !important;
  border-radius: var(--bk-theme-radius-6);
  overflow: hidden;
}

:deep(.collapse-panel .collapse-panel-title) {
  height: 32px !important;
  padding: 0 var(--bk-theme-space-16) !important;
  font-size: 12px;
  font-weight: 700;
  line-height: 32px !important;
  color: var(--bk-theme-color-neutral-2);
  background: var(--bk-theme-color-neutral-8);
}

:deep(.collapse-panel-title .audit-icon) {
  margin-right: 8px;
  font-size: 12px;
}

:deep(.card-content) {
  padding: 0;
  background-color: var(--bk-theme-color-neutral-10);
  border: 0;
  border-radius: 0;

  .result-section {
    padding: var(--bk-theme-space-24);
  }

  .top-search-table-title {
    margin: 0 0 var(--bk-theme-space-16);
    font-size: 12px;
    font-weight: 400;
    line-height: 20px;
    color: var(--bk-theme-color-neutral-3);
  }

  .table-field-divider {
    height: 1px;
    margin: 0 0 var(--bk-theme-space-16);
    background-color: var(--bk-theme-border-default);
  }

  .table-field-divider.is-inner {
    margin: var(--bk-theme-space-24) calc(var(--bk-theme-space-24) * -1);
  }

  .kv-columns {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 24px;
  }

  .kv-column {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }

  .kv-field-item {
    padding: 6px 0;
  }

  .kv-field-item :deep(.info-label) {
    width: 84px !important;
    max-width: 84px !important;
    min-width: 84px !important;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-color-neutral-3);
    text-align: right;
    flex: 0 0 84px !important;
  }

  .kv-columns .kv-field-item .info-value {
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-color-neutral-2);
    word-break: normal;
    overflow-wrap: break-word;
  }

  .pagination-wrapper {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    min-height: 42px;
    padding: var(--bk-theme-space-8) var(--bk-theme-space-16);
    background: var(--bk-theme-surface-default);

    :deep(.bk-pagination) {
      display: flex;
      align-items: center;
      justify-content: space-between;
      width: 100%;
    }

    /* 页码列表推到右边（多选器兜底） */
    :deep(.bk-pagination .bk-paging-list),
    :deep(.bk-pagination .bk-page-list),
    :deep(.bk-pagination .bk-pagination-list),
    :deep(.bk-pagination .is-last),
    :deep(.bk-pagination > *:nth-last-child(1)) {
      margin-left: auto;
    }


  }
}

.result-group {
  margin-bottom: var(--bk-theme-space-12);
}

.result-group:last-child {
  margin-bottom: 0;
}

.single-content {
  background-color: var(--bk-theme-surface-default);
}

.single-content .result-section {
  padding: 0;
}

.top-search-table {
  overflow: hidden;
  background: var(--bk-theme-surface-default);
  border: var(--bk-theme-table-frame-border);
  border-radius: var(--bk-theme-table-frame-radius);

  /* 只去掉这张结果表内容区的外框，单元格分隔线保留，不影响其他表格 */
  :deep(.t-table.t-table--bordered > .t-table__content),
  :deep(.t-table.t-table--bordered.t-table__header--fixed > .t-table__content) {
    border: 0;
    border-radius: 0;
  }

  /* 自定义滚动条隐藏了原生滚动条，分割线仍按滚动条宽度内缩，右侧会多出一条竖线 */
  :deep(.t-table__scroll-bar-divider) {
    display: none;
  }

  :deep(.t-table--bordered tbody > tr:last-child > td) {
    border-bottom: 1px solid var(--td-component-border);
  }

  /* 固定表头默认 fit-content，列宽不够时表头会停在内容宽度，右侧露出白底 */
  :deep(thead.t-table__header),
  :deep(.t-table__header--fixed.t-table__header) {
    width: 100%;
  }

  :deep(.t-table) {
    overflow: clip;
  }

  /* 核心修复：裁剪 TDesign Table 底部 L 型多余滚动条轨道 */
  :deep(.t-table__inner-wrapper),
  :deep(.t-table__scroll-container) {
    overflow: hidden;
  }

  :deep(.t-table--scroll-horizontal) {
    overflow-x: auto !important;
    overflow-y: hidden !important;
  }

  :deep(.t-table--scroll-vertical) {
    overflow-y: auto !important;
    overflow-x: hidden !important;
  }

  /* 固定滚动条宽度：hover 时不变宽，避免布局抖动 */
  :deep(.t-table--scroll-horizontal),
  :deep(.t-table--scroll-vertical),
  :deep(.t-table__inner-wrapper),
  :deep(.t-table__scroll-container) {
    scrollbar-width: thin;
    scrollbar-color: var(--bk-theme-border-strong) transparent;
  }

  /* WebKit: 固定尺寸，禁止 hover 变宽（覆盖 scroll-faker 组件的 14px !important） */
  :deep(.t-table--scroll-horizontal),
  :deep(.t-table--scroll-vertical),
  :deep(.t-table__inner-wrapper),
  :deep(.t-table__scroll-container) {
    &::-webkit-scrollbar,
    & .scrollbar-vertical::-webkit-scrollbar,
    & .scrollbar-horizontal::-webkit-scrollbar {
      height: 6px !important;
      width: 6px !important;
    }

    &:hover::-webkit-scrollbar,
    & .scrollbar-vertical:hover::-webkit-scrollbar,
    & .scrollbar-horizontal:hover::-webkit-scrollbar {
      height: 6px !important;
      width: 6px !important;
    }

    & .scrollbar-vertical,
    & .scrollbar-horizontal {
      &:hover::-webkit-scrollbar {
        height: 6px !important;
        width: 6px !important;
      }
    }

    &::-webkit-scrollbar-thumb,
    & .scrollbar-vertical::-webkit-scrollbar-thumb,
    & .scrollbar-horizontal::-webkit-scrollbar-thumb {
      background-color: var(--bk-theme-border-strong) !important;
      border-radius: var(--bk-theme-tag-radius) !important;
    }

    &:hover::-webkit-scrollbar-thumb,
    & .scrollbar-vertical:hover::-webkit-scrollbar-thumb,
    & .scrollbar-horizontal:hover::-webkit-scrollbar-thumb {
      background-color: #a3a6ad !important;
      border-radius: var(--bk-theme-tag-radius) !important;
    }

    &::-webkit-scrollbar-track,
    & .scrollbar-vertical::-webkit-scrollbar-track,
    & .scrollbar-horizontal::-webkit-scrollbar-track {
      background: transparent !important;
    }
  }
}
</style>
<style  lang="postcss">
/* tooltips 挂 body，与人名统一 14px */
.bk-popper.api-search-scene-admin-tips {
  max-width: 420px;
  font-size: 14px;
  line-height: 22px;
  word-break: break-all;
  white-space: normal;
}

.api-search-result-table {
  :deep(.t-table--header-wrapper) {
    background-color: var(--bk-theme-surface-muted) !important;
  }

  :deep(.t-table__footer) {
    background-color: var(--bk-theme-surface-default);
  }
}

/* 分页器：共x条/每页x条 在左且不换行，页码在右 */
.api-result-pagination .bk-pagination {
  display: flex !important;
  flex-wrap: nowrap;
  align-items: center;
  width: 100%;
}

.api-result-pagination .bk-pagination-total,
.api-result-pagination .bk-pagination-limit {
  display: inline-flex;
  flex: none;
  align-items: center;
  white-space: nowrap;
}

.api-result-pagination .bk-pagination-limit > div {
  white-space: nowrap;
}

.api-result-pagination .bk-pagination-list,
.api-result-pagination .bk-pagination > *:nth-last-child(1) {
  margin-left: auto !important;
}
</style>
