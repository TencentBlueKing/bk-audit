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
    :id="`panel-${props.uid}`"
    ref="panelRef"
    class="panel" />
</template>

<script setup lang="ts">
  import { onUnmounted, ref } from 'vue';

  import ToolManageService from '@service/tool-manage';

  import IamApplyDataModel from '@model/iam/apply-data';
  import ToolDetailModel from '@model/tool/tool-detail';

  import useMessage from '@hooks/use-message';

  import useEventBus from '@/hooks/use-event-bus';
  import useRequest from '@/hooks/use-request';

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
  }

  interface SearchItem {
    value: any;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
  }

  interface Props {
    uid: string;
    toolDetails: ToolDetailModel;
    isDrillDownOpen: boolean;
    drillDownItemConfig: DrillDownItem['drill_config'][0]['config'];
    drillDownItemRowData: Record<string, any>;
    searchList: SearchItem[];
    riskToolParams?: Record<string, any>;
  }

  interface Error {
    data: Record<string, any>,
    message: string,
    status: number
  }

  const props = withDefaults(defineProps<Props>(), {
    riskToolParams: () => ({}),
  });

  const emit = defineEmits<{
    executed: [];
  }>();

  let app: any;
  /** 最近一次成功挂载的执行签名。相同参数不再请求、不再 init。 */
  let loadedExecuteKey = '';
  /** 本次执行开始时的代数。关闭或销毁后自增，丢弃过期响应。 */
  let executeEpoch = 0;
  let pendingEpoch = 0;
  let pendingExecuteKey = '';

  const panelRef = ref<HTMLElement | null>(null);
  const panelId = ref('');
  const isExecuting = ref(false);
  const { messageError } = useMessage();
  const emitBus = useEventBus().emit;

  const buildToolVariables = () => props.searchList.map((item) => {
    if (item.field_category !== 'person_select') {
      return {
        raw_name: item.raw_name,
        value: item.value,
      };
    }
    return {
      raw_name: item.raw_name,
      value: item.value.length === 0 ? '' : item.value.join(','),
    };
  });

  const buildExecuteKey = () => JSON.stringify({
    uid: props.toolDetails?.uid || props.uid,
    variables: buildToolVariables(),
    risk: props.riskToolParams && Object.keys(props.riskToolParams).length > 0 ? props.riskToolParams : {},
    drillOpen: props.isDrillDownOpen,
    drillConfig: props.isDrillDownOpen ? props.drillDownItemConfig : [],
    drillRow: props.isDrillDownOpen ? props.drillDownItemRowData : {},
  });

  const clearLoadedChart = () => {
    executeEpoch += 1;
    loadedExecuteKey = '';
    if (app) {
      app.unmount();
      app = null;
    }
  };

  // 获取工具执行结果
  const {
    run: fetchToolsExecute,
  } = useRequest(ToolManageService.fetchToolsExecute, {
    defaultValue: {},
    onSuccess: (data) => {
      if (pendingEpoch !== executeEpoch) return;
      if (data?.data?.panel_id) {
        panelId.value = data.data.panel_id;
        loadedExecuteKey = pendingExecuteKey;
        initBK(panelId.value);
      }
      initializing = true;
      panelId.value = data.data.panel_id;
      initBK(panelId.value).then(() => {
        loadedExecuteKey = currentExecuteKey;
      })
        .finally(() => {
          initializing = false;
          isExecuting.value = false;
          emit('executed');
        });
    },
    onFinally: () => {
      if (!initializing) isExecuting.value = false;
    },
  });

  const buildExecuteKey = () => JSON.stringify({
    uid: props.toolDetails?.uid || props.uid,
    variables: props.searchList.map(item => ({
      raw_name: item.raw_name,
      value: item.value,
    })),
    drill: props.isDrillDownOpen ? props.drillDownItemConfig : [],
  });

  // 执行工具（使用 toolDetails.uid 作为真实工具uid来调用后端API）
  const executeTool = () => {
    const executeKey = buildExecuteKey();
    if (isExecuting.value || executeKey === loadedExecuteKey) return;
    pendingEpoch = executeEpoch;
    pendingExecuteKey = executeKey;
    isExecuting.value = true;
    fetchToolsExecute({
      uid: props.toolDetails?.uid || props.uid,
      params: {
        tool_variables: buildToolVariables(),
      },
      ...(props.riskToolParams && Object.keys(props.riskToolParams).length > 0 ? props.riskToolParams : {}),
    });
  };

  // 关闭弹窗时清理实例
  const closeBK = () => {
    clearLoadedChart();
  };

  // 加载脚本
  const loadScript = (src: string) => new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.onload = () => resolve(script);
    script.onerror = () => reject(new Error(`Failed to load script: ${src}`));
    document.head.appendChild(script);
  });

  // 错误处理
  const handleError = (_type: 'dashboard' | 'chart' | 'action' | 'others', err: Error) => {
    if (err.data.code === '9900403') {
      const iamResult = new IamApplyDataModel(err.data.data || {});
      // 页面展示没权限提示
      emitBus('permission-page', iamResult);
    } else {
      messageError(err.message);
    }
  };

  // 初始化 BKVision
  const initBK = async (id: string) => {
    if (app) {
      app.unmount();
      app = null;
    }
    if (panelRef.value) {
      panelRef.value.innerHTML = '';
    }

    const filters: Record<string, any> = {};
    const drillDownFilters: Record<string, any> = {};
    const constants: Record<string, any> = {};

    // 初始化将默认值添加到常量中
    props.toolDetails?.config.input_variable.forEach((item: any) => {
      if (item.default_value && (Array.isArray(item.default_value) ? item.default_value.length > 0 : true)) {
        if (item.field_category === 'variable') {
          constants[item.raw_name] = item.default_value || '';
        } else {
          filters[item.raw_name] = item.default_value;
        }
      } else if (item.field_category === 'variable') {
        constants[item.raw_name] = '';
      }
    });

    // URL 传参 / 用户输入优先覆盖默认值
    props.searchList?.forEach((item) => {
      const hasValue = item.value !== null && item.value !== undefined && item.value !== ''
        && (!Array.isArray(item.value) || item.value.length > 0);
      if (!hasValue) return;
      if (item.field_category === 'variable') {
        constants[item.raw_name] = item.value;
      } else {
        filters[item.raw_name] = item.value;
      }
    });

    // 将风险工具参数添加到常量中
    if (props.riskToolParams && Object.keys(props.riskToolParams).length > 0) {
      Object.keys(props.riskToolParams).forEach((key) => {
        if (props.riskToolParams && key in props.riskToolParams) {
          constants[key] = props.riskToolParams[key];
        } else {
          constants[key] = '';
        }
      });
    }

    // 下钻 常量使用下钻的值
    if (props.isDrillDownOpen) {
      props.drillDownItemConfig.forEach((item) => {
        // 根据源字段名称查找对应的字段分类
        const fieldCategory = props.toolDetails?.config.input_variable
          .find((i: any) => i.raw_name === item.source_field)?.field_category;

        // 字段引用未选择目标字段：按未映射变量处理，保留工具默认值（与执行时参数组装口径一致）
        if (item.target_value_type === 'field' && !item.target_value) return;

        if (item.target_value_type === 'field') { // 目标值为字段引用类型
          if (item.target_field_type === 'basic' || !item.target_field_type) {
            // 从根对象中获取字段值
            if (fieldCategory === 'variable') {
              // 变量类型字段：存储到 constants 中，用于工具执行时的参数传递
              constants[item.source_field] = props.drillDownItemRowData?.[item.target_value] ?? '';
            } else {
              // 过滤器类型字段：存储到 drillDownFilters 中，用于数据过滤
              drillDownFilters[item.source_field] = props.drillDownItemRowData?.[item.target_value] ?? '';
            }
          } else {
            // 从 event_data 嵌套对象中获取字段值
            if (fieldCategory === 'variable') {
              // 变量类型字段：存储到 constants 中
              constants[item.source_field] = props.drillDownItemRowData?.event_data?.[item.target_value] ?? '';
            } else {
              // 过滤器类型字段：存储到 drillDownFilters 中
              drillDownFilters[item.source_field] = props.drillDownItemRowData?.event_data?.[item.target_value] ?? '';
            }
          }
        } else { // 目标值为固定值类型
          if (fieldCategory === 'variable') {
            // 变量类型字段：直接使用固定值，存储到 constants 中
            constants[item.source_field] = item.target_value || '';
          } else {
            // 过滤器类型字段：直接使用固定值，存储到 drillDownFilters 中
            drillDownFilters[item.source_field] = item.target_value;
          }
        }
      });
    }

    try {
      if (!window.BkVisionSDK) {
        await loadScript('https://staticfile.qq.com/bkvision/pbb9b207ba200407982a9bd3d3f2895d4/latest/main.js');
      }
      app = await window.BkVisionSDK.init(
        `#panel-${props.uid}`,
        id,
        {
          apiPrefix: `${window.PROJECT_CONFIG.AJAX_URL_PREFIX}/bkvision/`,
          chartToolMenu: [
            { type: 'tool', id: 'fullscreen', build_in: true },
            { type: 'tool', id: 'refresh', build_in: true },
            { type: 'menu', id: 'excel', build_in: true },
          ],
          // 默认筛选值生效，再由有效的下钻映射覆盖（空目标字段的映射已跳过）
          filters: { ...filters, ...drillDownFilters },
          constants,
          handleError,
        },
      );
    } catch (error) {
      console.error(error);
    }
  };
  defineExpose({
    executeTool,
    panelRef,
    closeBK,
  });

  // 组件销毁时清理实例（作为后备机制）
  onUnmounted(() => {
    clearLoadedChart();
  });
</script>

<style scoped lang="postcss">
.panel {
  width: 100%;
  height: 100%;
}
</style>
