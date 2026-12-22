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
    class="log-report-list"
    :class="{ 'with-create-form': showCreateForm }">
    <div class="header">
      <div class="title">
        <span class="title-text">日志数据上报</span>
        <span class="title-desc-line" />
        <span class="title-desc">所有采集任务将合并为一份系统在审计中心的日志</span>
      </div>
      <bk-button
        v-if="!showCreateForm"
        icon="plus-line"
        theme="primary"
        @click="handleCreateLogReport">
        新建日志上报
      </bk-button>
    </div>
    <!-- 列表 -->
    <div
      ref="listRef"
      :style="showCreateForm ? undefined : { height: `${listHeight}px` }">
      <bk-loading
        class="log-report-skeleton"
        :loading="isListLoading"
        :style="showCreateForm ? undefined : { height: `${listHeight}px` }">
        <!-- 如果有采集任务或api推送才显示 -->
        <scroll-faker
          v-if="hasCollectorData || data.enabled"
          class="data-list">
          <!-- 有api推送才显示 -->
          <div
            v-if="data.enabled"
            class="data-card">
            <div class="card-main">
              <audit-icon
                class="card-icon"
                svg
                type="api-4" />
              <div class="card-info">
                <div class="card-title">
                  <span class="name">{{ token.collector_config_name }}</span>
                  <span class="sub-name">{{ token.collector_config_name_en }}</span>
                </div>
                <div class="card-api-push-info">
                  <!-- token -->
                  <div class="field-token">
                    <span class="field-label">Token：</span>
                    <template v-if="isHide">
                      <span
                        v-bk-tooltips="{content: token.token, placement: 'top', extCls:'token-tooltips'}"
                        class="field-value">{{ token.token }}</span>
                    </template>
                    <div v-else>
                      <span
                        v-for="i in 7"
                        :key="i"
                        class="encryption" />
                    </div>
                    <span
                      class="operation-icon">
                      <auth-component
                        action-id="edit_system"
                        :resource="routeSystemId">
                        <audit-icon
                          :type="isHide?'view':'hide'"
                          @click.stop="() => isHide = !isHide" />
                      </auth-component>
                      <auth-component
                        action-id="edit_system"
                        :resource="routeSystemId">
                        <audit-icon
                          v-bk-tooltips="t('复制')"
                         
                          type="copy"
                          @click.stop="() => execCopy(token.token, t('复制成功'))" style="margin-left: var(--bk-theme-space-12)" />
                      </auth-component>
                    </span>
                  </div>
                  <!-- endpoint -->
                  <div
                    v-if="data.hosts.length"
                    class="field-endpoint">
                    <span class="field-label">EndPoint：</span>
                    <div class="endpoint-list">
                      <div
                        v-for="value in data.hosts"
                        :key="value"
                        class="endpoint-item">
                        {{ value }}
                      </div>
                    </div>
                    <div class="operation-icon">
                      <audit-icon
                        v-bk-tooltips="t('复制')"
                       
                        type="copy"
                        @click.stop="execCopy(data.hosts.map((item: string)=>item).join('\n'))" style="margin-left: var(--bk-theme-space-12)" />
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div class="card-footer">
              <!-- 只有成功和失败 -->
              <div
                class="card-status"
                :class="[
                  apiPushStatusMap[token.collector_config_id]?.icon === 'cuo' ? 'status-danger' : 'status-success'
                ]">
                <audit-icon
                  style="font-size: 14px;"
                  svg
                  :type="apiPushStatusMap[token.collector_config_id]?.icon" />
                <span
                  class="status-text">
                  {{ statusTextMap[apiPushStatusMap[token.collector_config_id]?.icon] }}
                </span>
              </div>
              <!-- 最新一条数据 -->
              <div class="card-extra">
                <template v-if="token.tail_log_time">
                  <span class="latest-label">最新一条数据 {{ token.tail_log_time }}</span>
                  <bk-button
                    style="font-size: 12px;"
                    text
                    theme="primary"
                    @click="handleApiPushTaillog()">
                    {{ t('查看') }}
                  </bk-button>
                </template>
                <template v-else>
                  <span class="latest-label">{{ t('无最新数据') }}</span>
                </template>
              </div>
            </div>
            <div class="collector-item-operation">
              <api-push-render-operation
                :data="{
                  token: token.token,
                  hosts: data.hosts,
                  collector_config_name: token.collector_config_name,
                }" />
            </div>
            <recent-data
              v-if="showRecentDataMap['api']"
              :data="collectorDataMap['api']"
              @fold="showRecentDataMap['api'] = false" />
          </div>

          <!-- log 列表 -->
          <template v-if="collectorLists.length">
            <div
              v-for="item in collectorLists"
              :key="item.collector_config_id"
              class="data-card">
              <div class="card-main">
                <audit-icon
                  class="card-icon"
                  svg
                  type="pull" />
                <div class="card-info">
                  <div class="card-title">
                    <span class="name">{{ item.custom_type }}</span>
                    <span class="sub-name">{{ item.collector_config_name }}</span>
                  </div>
                </div>
              </div>
              <div class="card-footer">
                <!-- 失败、成功、未完成、配置中、配置失败 -->
                <div
                  class="card-status"
                  :class="[
                    statusMap[item.collector_config_id]?.icon === 'cuo'
                      ? 'status-danger'
                      : statusMap[item.collector_config_id]?.icon === 'completed'
                        ? 'status-success'
                        : 'status-warning',
                  ]">
                  <audit-icon
                    :class="{
                      'rotate-loading': statusMap[item.collector_config_id]?.isRunning,
                    }"
                    style="font-size: 14px;"
                    svg
                    :type="statusMap[item.collector_config_id]?.icon" />
                  <span
                    v-bk-tooltips="{
                      content: item.clean_status_msg,
                      disabled: item.clean_status !== 'failed' || !item.clean_status_msg,
                    }"
                    class="status-text">
                    {{ statusTextMap[statusMap[item.collector_config_id]?.status]
                      || statusTextMap[statusMap[item.collector_config_id]?.icon] }}
                  </span>
                  <bk-button
                    v-if="statusMap[item.collector_config_id]?.icon === 'weiwancheng'
                      || statusMap[item.collector_config_id]?.status === 'CONFIG_FAILED'"
                    text
                    theme="primary"
                    @click="handleCollectorConfig(item.collector_config_id)">
                    {{ t('继续配置') }}
                  </bk-button>
                </div>
                <!-- 最新一条数据 -->
                <div class="card-extra">
                  <template v-if="item.tail_log_time">
                    <span class="latest-label">最新一条数据 {{ item.tail_log_time }}</span>
                    <bk-button
                      style="font-size: 12px;"
                      text
                      theme="primary"
                      @click="handleCollectorTaillog(item.collector_config_id, item.collector_config_name)">
                      {{ t('查看') }}
                    </bk-button>
                  </template>
                  <template v-else>
                    <span class="latest-label">{{ t('无最新数据') }}</span>
                  </template>
                </div>
              </div>
              <div class="collector-item-operation">
                <component
                  :is="statusCom[statusMap[item.collector_config_id]?.operation]"
                  :data="item"
                  @get-collector-lists="handleFetchLists" />
              </div>
              <recent-data
                v-if="showRecentDataMap[`collector_${item.collector_config_id}`]"
                :data="collectorDataMap[`collector_${item.collector_config_id}`]"
                @fold="showRecentDataMap[`collector_${item.collector_config_id}`] = false" />
            </div>
          </template>

          <!-- bkbase 列表 -->
          <template v-if="dataIdList.length">
            <div
              v-for="item in dataIdList"
              :key="item.bk_data_id"
              class="data-card">
              <div class="card-main">
                <audit-icon
                  class="card-icon"
                  svg
                  type="pull" />
                <div class="card-info">
                  <div class="card-title">
                    <span class="name">bkbase</span>
                    <span class="sub-name">{{ item.collector_config_name }}</span>
                  </div>
                </div>
              </div>
              <div class="card-footer">
                <!-- 成功、未完成、配置中、配置失败 -->
                <div
                  class="card-status"
                  :class="[
                    dataIdStatusMap[item.bk_data_id]?.icon === 'cuo'
                      ? 'status-danger'
                      : dataIdStatusMap[item.bk_data_id]?.icon === 'completed'
                        ? 'status-success'
                        : 'status-warning',
                  ]">
                  <audit-icon
                    :class="{
                      'rotate-loading': dataIdStatusMap[item.bk_data_id]?.isRunning,
                    }"
                    style="font-size: 14px;"
                    svg
                    :type="dataIdStatusMap[item.bk_data_id]?.icon" />
                  <span
                    v-bk-tooltips="{
                      content: item.clean_status_msg,
                      disabled: item.clean_status !== 'failed' || !item.clean_status_msg,
                    }"
                    class="status-text">
                    {{ statusTextMap[dataIdStatusMap[item.bk_data_id]?.status]
                      || statusTextMap[dataIdStatusMap[item.bk_data_id]?.icon] }}
                  </span>
                  <bk-button
                    v-if="dataIdStatusMap[item.bk_data_id]?.icon === 'weiwancheng'
                      || dataIdStatusMap[item.bk_data_id]?.status === 'CONFIG_FAILED'"
                    text
                    theme="primary"
                    @click="handleDataIdConfig(item.bk_data_id)">
                    {{ t('继续配置') }}
                  </bk-button>
                </div>
                <!-- 最新一条数据 -->
                <div class="card-extra">
                  <template v-if="item.tail_log_time">
                    <span class="latest-label">最新一条数据 {{ item.tail_log_time }}</span>
                    <bk-button
                      style="font-size: 12px;"
                      text
                      theme="primary"
                      @click="handleDataIdTaillog(item.bk_data_id, item.collector_config_name, 'bkbase')">
                      {{ t('查看') }}
                    </bk-button>
                  </template>
                  <template v-else>
                    <span class="latest-label">{{ t('无最新数据') }}</span>
                  </template>
                </div>
              </div>
              <div class="collector-item-operation">
                <component
                  :is="dataIdStatusCom[dataIdStatusMap[item.bk_data_id].operation]"
                  ref="dataIdStatusComRef"
                  :data="item"
                  @get-collector-lists="handleDataIdList" />
              </div>
              <recent-data
                v-if="showRecentDataMap[`dataid_${item.bk_data_id}`]"
                :data="collectorDataMap[`dataid_${item.bk_data_id}`]"
                @fold="showRecentDataMap[`dataid_${item.bk_data_id}`] = false" />
            </div>
          </template>
        </scroll-faker>
        <!-- 接入流程里始终展示新建数据上报表单，有数据时上方回显已上报日志 -->
        <div
          v-if="showCreateForm"
          class="empty-content with-create-form">
          <log-create
            ref="logCreateRef"
            show-form-actions
            @create-log-report="handleCreateLogReport"
            @refresh="fetchAllData" />
        </div>
        <!-- 暂无数据 -->
        <div
          v-else-if="!hasCollectorData && !data.enabled"
          class="empty-content">
          <bk-exception
            description="暂无数据"
            type="empty" />
        </div>
      </bk-loading>
    </div>
  </div>
</template>

<script setup lang="ts">
  import {
    type Component,
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import LogCreate from '@views/system-manage/log-create/components/index.vue';

  import CollectorManageService from '@service/collector-manage';
  import DataIdManageService from '@service/dataid-manage';

  import BatchSubscriptionStatusModel from '@model/collector/batch-subscription-status';
  import type CollectorModel from '@model/collector/collector';
  import CollectorDetailModel from '@model/collector/collector-detail';

  import {
    execCopy,
    getOffset,
    readRouteSystemId,
  } from '@utils/assist';

  import ApiPushRenderOperation from './components/api-push-render-operation/index.vue';
  import RenderDataIdConfig from './components/dataid-render-config.vue';
  import RenderDataIdOperation from './components/dataid-render-operation/index.vue';
  import RecentData from './components/recent-data.vue';
  import RenderConfig from './components/render-config.vue';
  import RenderDetail from './components/render-detail.vue';
  import RenderOperation from './components/render-operation/index.vue';

  import useRequest from '@/hooks/use-request';

  interface Props {
    showCreateForm?: boolean;
  }
  interface Emits {
    (e: 'dataEnabled', value: boolean): void;
  }

  withDefaults(defineProps<Props>(), { showCreateForm: false });
  const emits = defineEmits<Emits>();

  interface IStatus {
    [status: string]: Component
  }
  interface CollectorData {
    id: number|string;
    name: string;
    type?: string;
  }

  const { t } = useI18n();
  const router = useRouter();
  const route = useRoute();
  const routeSystemId = computed(() => readRouteSystemId(route));

  const listRef = ref();
  const logCreateRef = ref();
  const dataIdStatusComRef = ref();
  const isHide = ref(false);
  const listHeight = ref(0);
  const isListLoading = ref(true);

  const showRecentDataMap = ref<Record<string, boolean>>({});
  const collectorDataMap = ref<Record<string, CollectorData>>({});

  const statusMap = ref<Record<string, BatchSubscriptionStatusModel>>({});
  const dataIdStatusMap =  ref<Record<string, BatchSubscriptionStatusModel>>({});
  const apiPushStatusMap = ref<Record<string, BatchSubscriptionStatusModel>>({});

  const statusTextMap = ref<Record<string, string>>({
    cuo: t('数据上报异常'),
    completed: t('数据上报正常'),
    weiwancheng: t('未完成配置，请'),
    CONFIGURING: t('配置中'),
    CONFIG_FAILED: t('配置失败'),
  });
  const statusCom: IStatus = {
    config: RenderConfig,
    operation: RenderOperation,
    defailt: RenderDetail,
  };
  const dataIdStatusCom: IStatus = {
    config: RenderDataIdConfig,
    operation: RenderDataIdOperation,
  };

  const hasCollectorData = computed(() => collectorLists.value.length > 0 || dataIdList.value.length > 0);

  // 按选择页的上报方式直达下一步页面（与 log-create 的 resolveNextComponent 口径一致）
  const resolveCreateType = (formData?: { logType?: string; reportMethod?: string }) => {
    if (formData?.reportMethod === 'bkbase') {
      return 'bkbase';
    }
    if (formData?.logType === 'apiPush') {
      return 'newLogApi';
    }
    return 'newLogCollector';
  };

  const getCreateType = () => resolveCreateType(logCreateRef.value?.formData);

  const handleCreateLogReport = () => {
    const url = router.resolve({
      name: 'logCreate',
      params: {
        systemId: routeSystemId.value,
      },
      query: {
        type: getCreateType(),
      },
    }).href;
    window.open(url, '_blank');
  };

  const handleApiPushTaillog = () => {
    const key = 'api';
    showRecentDataMap.value[key] = !showRecentDataMap.value[key];
    if (showRecentDataMap.value[key]) {
      collectorDataMap.value[key] = { id: 'api', name: 'API' };
    }
  };

  // 查看上报数据log
  const handleCollectorTaillog = (collectorConfigId: number, collectorConfigName: string) => {
    const key = `collector_${collectorConfigId}`;
    showRecentDataMap.value[key] = !showRecentDataMap.value[key];
    if (showRecentDataMap.value[key]) {
      collectorDataMap.value[key] = { id: collectorConfigId, name: collectorConfigName };
    }
  };

  // 查看上报数据bkbase
  const handleDataIdTaillog = (bkDataId: number, collectorConfigName: string, type: string) => {
    const key = `dataid_${bkDataId}`;
    showRecentDataMap.value[key] = !showRecentDataMap.value[key];
    if (showRecentDataMap.value[key]) {
      collectorDataMap.value[key] = { id: bkDataId, name: collectorConfigName, type };
    }
  };

  const {
    run: fecthDetail,
  } = useRequest(DataIdManageService.fecthDetail, {
    defaultValue: null,
  });

  // 继续配置bkbase
  const handleDataIdConfig = (bkDataId: number) => {
    fecthDetail({
      bk_data_id: bkDataId,
    }).then(() => {
      router.push({
        name: 'logDataIdEdit',
        params: {
          systemId: routeSystemId.value,
          bkDataId,
        },
        query: {
          step: 2, // 字段清洗
          type: 'bkbase',
        },
      });
    });
  };

  const {
    run: fetchCollectorsById,
  } = useRequest(CollectorManageService.fetchCollectorsById, {
    defaultValue: new CollectorDetailModel(),
  });

  // 继续配置log
  const handleCollectorConfig = (collectorConfigId: number) => {
    fetchCollectorsById({
      id: collectorConfigId,
    }).then((result) => {
      router.push({
        name: 'logCollectorEdit',
        params: {
          systemId: routeSystemId.value,
          collectorConfigId,
        },
        query: {
          collector_config_id: collectorConfigId,
          task_id_list: result.task_id_list.join(','),
          step: 4, // 字段清洗
          environment: result.environment,
          type: 'newLogCollector',
        },
      });
    });
  };

  const handleFetchLists = () => {
    fetchList({
      system_id: routeSystemId.value,
    });
  };

  const handleDataIdList = () => {
    fetchSystemDataIdList({
      system_id: routeSystemId.value,
    });
  };

  // 获取token
  const {
    run: fetchApiPush,
    data: token,
  }  = useRequest(CollectorManageService.fetchApiPush, {
    defaultValue: {},
    onSuccess: () => {
      // 获取apipush最新数据用于判断状态
      fetchApiPushTailLog({
        system_id: routeSystemId.value,
      });
    },
  });

  // 获取启用状态&上报host （无需单独鉴权）
  const {
    data,
    run: fetchApiPushHost,
  }  = useRequest(CollectorManageService.fetchApiPushHost, {
    defaultValue: {
      enabled: false,
      hosts: [],
    },
    defaultParams: {
      system_id: routeSystemId.value,
    },
  });

  // 用于判断apipush的状态和数据获取
  const {
    run: fetchApiPushTailLog,
    // data: apiPushTailLogData,
  } = useRequest(CollectorManageService.fetchApiPushTailLog, {
    defaultParams: {
      system_id: routeSystemId.value,
    },
    defaultValue: [],
    onSuccess: (data) => {
      apiPushStatusMap.value[token.value.collector_config_id] = new BatchSubscriptionStatusModel();
      // apipush 只有成功和失败
      if (data.length) {
        apiPushStatusMap.value[token.value.collector_config_id].status = 'SUCCESS';
        // 最新一条数据时间
        token.value.tail_log_time = data[0].origin.datetime;
      } else {
        apiPushStatusMap.value[token.value.collector_config_id].status = 'FAILED';
      }
    },
  });

  /**
   * 批量获取下发状态
   */
  const {
    run: fetchBatchSubscriptionStatus,
  } = useRequest(CollectorManageService.fetchBatchSubscriptionStatus, {
    defaultValue: [],
    onSuccess: (result) => {
      result.forEach((item) => {
        statusMap.value[item.collector_id] = item;
      });
      // log 有成功、失败、未完成，以及 V4 清洗的配置中/配置失败
      collectorLists.value.forEach((item: CollectorModel) => {
        const currentStatus = statusMap.value[item.collector_config_id];
        if (!currentStatus) {
          return;
        }
        if (item.clean_status === 'configuring') {
          currentStatus.status = 'CONFIGURING';
        } else if (item.clean_status === 'failed') {
          currentStatus.status = 'CONFIG_FAILED';
        } else if (item.clean_status === 'unconfigured') {
          if (currentStatus.status === 'SUCCESS') {
            currentStatus.status = 'WARNING';
          }
        } else if (!item.clean_status && currentStatus.status === 'SUCCESS' && !item.bkbase_table_id) {
          // 兼容旧后端未返回 clean_status 的情况
          currentStatus.status = 'WARNING';
        }
      });
    },
  });

  const {
    data: collectorLists,
    run: fetchList,
  } = useRequest(CollectorManageService.fetchList, {
    defaultValue: [],
    onSuccess: (result) => {
      if (result.length) {
        const collectorIdLists = result.map(item => item.collector_config_id).join(',');
        result.forEach((item) => {
          statusMap.value[item.collector_config_id] = {} as BatchSubscriptionStatusModel;
        });
        fetchBatchSubscriptionStatus({
          collector_id_list: collectorIdLists,
        });
      }
    },
  });

  const {
    data: dataIdList,
    run: fetchSystemDataIdList,
  } = useRequest(DataIdManageService.fetchSystemDataIdList, {
    defaultValue: [],
    onSuccess(result) {
      result.forEach((item) => {
        const statusItem = new BatchSubscriptionStatusModel();
        if (item.clean_status === 'configuring') {
          statusItem.status = 'CONFIGURING';
        } else if (item.clean_status === 'failed') {
          statusItem.status = 'CONFIG_FAILED';
        } else if (item.clean_status === 'unconfigured') {
          statusItem.status = 'WARNING';
        } else if (item.clean_status === 'ready') {
          statusItem.status = 'SUCCESS';
        } else {
          // 兼容旧后端未返回 clean_status 的情况
          statusItem.status = item.bkbase_table_id ? 'SUCCESS' : 'WARNING';
        }
        dataIdStatusMap.value[item.bk_data_id] = statusItem;
      });
    },
  });

  const fetchAllData = () => {
    const systemId = routeSystemId.value;
    const apiPushPromise = fetchApiPush({
      system_id: systemId,
    });
    const apiPushHostPromise = fetchApiPushHost({
      system_id: systemId,
    });
    const collectorPromise = fetchList({
      system_id: systemId,
    });
    const dataIdPromise = fetchSystemDataIdList({
      system_id: systemId,
    });

    Promise.all([apiPushPromise, apiPushHostPromise, collectorPromise, dataIdPromise]).finally(() => {
      isListLoading.value = false;
      // 已有采集任务或 API PUSH 即视为已完成日志上报
      emits('dataEnabled', hasCollectorData.value || data.value.enabled);
    });

    nextTick(() => {
      const { top } = getOffset(listRef.value);
      listHeight.value = window.innerHeight - top - 80;
    });
  };

  const hasConfiguring = computed(() => (
    collectorLists.value.some((item: CollectorModel) => item.clean_status === 'configuring')
    || dataIdList.value.some((item: CollectorModel) => item.clean_status === 'configuring')
  ));

  let configuringTimer: ReturnType<typeof setInterval> | null = null;
  const refreshConfiguring = () => {
    if (document.hidden) {
      return;
    }
    fetchList({ system_id: routeSystemId.value });
    fetchSystemDataIdList({ system_id: routeSystemId.value });
  };
  const stopConfiguringPolling = () => {
    if (configuringTimer) {
      clearInterval(configuringTimer);
      configuringTimer = null;
    }
  };
  const handleVisibilityChange = () => {
    if (!document.hidden && hasConfiguring.value) {
      refreshConfiguring();
    }
  };
  watch(hasConfiguring, (value) => {
    if (!value) {
      stopConfiguringPolling();
      return;
    }
    if (!configuringTimer) {
      configuringTimer = setInterval(refreshConfiguring, 10000);
    }
  }, { immediate: true });

  onMounted(() => {
    document.addEventListener('visibilitychange', handleVisibilityChange);
    fetchAllData();
  });

  onBeforeUnmount(() => {
    stopConfiguringPolling();
    document.removeEventListener('visibilitychange', handleVisibilityChange);
  });

</script>

<style scoped lang="postcss">
.log-report-list {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
  background: var(--bk-theme-surface-default);
  border-radius: var(--bk-theme-card-radius);
  box-shadow: var(--bk-theme-card-shadow);
}

.log-report-skeleton {
  flex: 1;
}

.header {
  margin-bottom: var(--bk-theme-space-16);

  .title {
    display: flex;
    margin-bottom: var(--bk-theme-space-12);
    align-items: center;

    .title-text {
      font-size: var(--bk-theme-font-size-base);
      font-weight: 600;
      line-height: 26px;
      color: var(--bk-theme-text-strong);
    }

    .title-desc {
      font-size: 12px;
      color: var(--bk-theme-text-weak);
      vertical-align: middle;
    }

    .title-desc-line {
      width: 1px;
      height: 12px;
      margin: 0 var(--bk-theme-space-12);
      background: var(--bk-theme-text-weak);
    }
  }
}


.empty-content {
  display: flex;
  height: 100%;
  flex: 1;
  align-items: center;
  justify-content: center;
}

/* 接入流程里直接展示新建数据上报表单 */
/* 表单收起时由卡片自身提供底部留白，避免 margin 折叠与 flex 拉伸影响 */
.log-report-list.with-create-form:has(.form-collapse-title.is-folded) {
  padding-bottom: var(--bk-theme-space-24);

  .empty-content.with-create-form {
    flex: 0 0 auto;
  }
}

.log-report-list.with-create-form {
  padding-top: var(--bk-theme-space-16);
  padding-bottom: 0;

  .header {
    margin-bottom: 0;
  }

  .title {
    margin-bottom: 0;
  }
}

.empty-content.with-create-form {
  display: block;
  height: auto;
  margin-top: var(--bk-theme-space-24);
}

/* 接入流程里回显卡片随内容撑开，不用固定高度滚动 */
.log-report-list.with-create-form :deep(.data-list) {
  height: auto;
  margin-top: var(--bk-theme-space-24);
}

:deep(.log-create-wrapper .log-form) {
  margin-top: 0;
}

:deep(.log-create-wrapper .guide-steps-wrapper) {
  margin-top: 0;
}

:deep(.log-create-wrapper) {
  padding: 0;
  background: transparent;
  border-radius: 0;
  box-shadow: none;
}

:deep(.log-create-wrapper .log-create-header),
:deep(.log-create-wrapper .footer-actions) {
  display: none;
}

:deep(.data-list) {
  height: 100%;padding: var(--bk-theme-space-16) var(--bk-theme-space-16);
  background: var(--bk-theme-surface-subtle);
  border-radius: var(--bk-theme-radius-8);

  .scroll-faker-content {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
  }

  .data-card {
    position: relative;
    display: flex;
    padding: var(--bk-theme-space-16);
    background: var(--bk-theme-surface-default);
    border-radius: var(--bk-theme-radius-8);

    /* box-shadow: 0 2px 4px 0 #0d191929; */
    flex-direction: column;
    gap: var(--bk-theme-space-16);

    .card-main {
      display: flex;
      gap: var(--bk-theme-space-16);

      .card-icon {
        display: flex;
        width: 50px;
        height: 50px;
        justify-content: center;
      }

      .card-info {
        flex: 1;
        display: flex;
        flex-direction: column;
        gap: var(--bk-theme-space-8);

        .card-title .name {
          font-size: 14px;
          font-weight: 700;
          color: var(--bk-theme-text-strong);
        }

        .card-title .sub-name {
          display: block;
          margin-top: var(--bk-theme-space-4);
          font-size: 14px;
          line-height: 18px;
          color: var(--bk-theme-text-weak);
        }

        .card-api-push-info {
          display: flex;
          gap: var(--bk-theme-space-8);

          .field-token,
          .field-endpoint {
            display: flex;
            min-width: 400px;
            padding: var(--bk-theme-space-6) var(--bk-theme-space-12);
            font-size: 12px;
            color: var(--bk-theme-text-default);
            background-color: var(--bk-theme-surface-subtle);
            align-items: center;
            gap: var(--bk-theme-space-6);

            .encryption {
              display: inline-block;
              width: 5px;
              height: 5px;
              margin-right: var(--bk-theme-space-4);
              cursor: pointer;
              background-color: var(--bk-theme-text-default);
              border-radius: 50%;
            }

            .operation-icon {
              display: none;
              padding: 0 var(--bk-theme-space-12);
              font-size: 14px;
              color: var(--bk-theme-color-brand-2);
              cursor: pointer;

              .ml12 {
                margin-left: var(--bk-theme-space-12);
              }
            }

            .field-value {
              display: inline-block;
              width: 251px;
              overflow: hidden;
              text-overflow: ellipsis;
            }

            &:hover {
              .operation-icon {
                display: inline-block;
              }
            }
          }

          .field-endpoint {
            flex: 1;

            .endpoint-item {
              margin-bottom: var(--bk-theme-space-4);
              line-height: 20px;
              color: var(--bk-theme-text-strong);

              &:last-child {
                margin-bottom: 0;
              }
            }
          }
        }
      }
    }

    .card-footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: var(--bk-theme-space-16);

      .card-status {
        display: flex;
        align-items: center;
        gap: var(--bk-theme-space-8);
      }

      .status-text {
        font-size: 12px;

        /* color: var(--bk-theme-text-default); */
      }

      .status-success {
        color: var(--bk-theme-color-success-2);
      }

      .status-warning {color: var(--bk-theme-color-warn-2);
      }

      .status-danger {
        color: var(--bk-theme-color-danger-2);
      }

      .card-extra {
        display: flex;
        align-items: center;
        gap: var(--bk-theme-space-8);
        color: var(--bk-theme-text-default);
      }

      .latest-label {
        font-size: 12px;
      }

      .pending-label {
        font-size: 12px;
        color: var(--bk-theme-text-default);
      }
    }

    .collector-item-operation {
      position: absolute;
      top: 8px;
      right: 0;
      display: none;
    }

    &:hover {
      .collector-item-operation {
        display: block;
      }
    }
  }
}
</style>


