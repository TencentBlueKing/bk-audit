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
    ref="dialogRef"
    class="tools-use-dialog"
    draggable
    :esc-close="false"
    :fullscreen="isFullScreen"
    :is-show="isShow"
    render-directive="show"
    :show-mask="false"
    :style="{
      'z-index': dialogIndex,
      'position': 'absolute'
    }"
    :width="dialogWidth"
    :z-index="dialogIndex"
    @click="handleClickDialog"
    @closed="handleCloseDialog">
    <template #header>
      <div
        v-if="isShowTags"
        class="dialog-tool">
        <dialog-header
          ref="dialogHeaderRef"
          :tabs="tabs"
          @click-item="handleChangeTool" />
      </div>
      <div
        class="header"
        :style="`margin-top: ${isShowTags ? '10px' : '24px'};`">
        <div class="header-left">
          <audit-icon
            class="full-screen-img"
            svg
            :type="isFullScreen ? 'un-full-screen-2' : 'full-screen'"
            @click="() => isFullScreen = !isFullScreen" />
        </div>
        <div class="top-right">
          <img
            v-if="getToolTypeMark(toolDetails?.tool_type)"
            alt=""
            class="top-left-icon"
            :src="getToolTypeMark(toolDetails?.tool_type)">
          <audit-icon
            v-else
            class="top-left-icon"
            svg
            :type="toolDetails ? toolIconMap[toolDetails.tool_type] || '' : ''" />
          <div class="top-right-box">
            <div class="top-right-title">
              <tool-tips
                class="top-right-name"
                :data="toolDetails?.name || ''" />
              <bk-tag
                v-for="(tag, tagIndex) in toolDetails?.tags?.slice(0, 3)"
                :key="tagIndex"
                class="desc-tag">
                {{ tagsEnums.find(item => item.tag_id === tag)?.tag_name || tag }}
              </bk-tag>
              <bk-tag
                v-if="toolDetails?.tags && toolDetails.tags.length > 3"
                v-bk-tooltips="{
                  content: tagContent(toolDetails.tags),
                  placement: 'top',
                }"
                class="desc-tag">
                + {{ toolDetails.tags.length - 3
                }}
              </bk-tag>
              <bk-tag
                class="desc-tag desc-tag-info"
                theme="info"
                @click="handlesStrategiesClick(toolDetails)">
                {{ t('运用在') }} {{ toolDetails?.strategies?.length }} {{ t('个策略中') }}
              </bk-tag>
            </div>
            <div class="top-right-desc">
              {{ toolDetails?.description }}
            </div>
          </div>
        </div>
      </div>
    </template>
    <template #default>
      <div class="top-line" />
      <div
        id="scroll-dialog-content"
        :class="{ 'is-api-tool': toolDetails?.tool_type === 'api' }"
        :style="{ height: dialogHeight }">
        <scroll-faker>
          <tool-content
            v-if="toolDetails?.tool_type === 'api'"
            ref="toolContentRef"
            auto-execute-on-enter
            :content-style="{ height: 'auto' }"
            :drill-down-item-config="drillDownItemConfig"
            :drill-down-item-row-data="drillDownItemRowData"
            :get-tool-name-and-type="getToolNameAndType"
            :is-drill-down-open="isDrillDownOpen"
            :max-height="dialogTableHeight"
            :risk-tool-params="riskToolParams"
            :search-list="searchList"
            :source="source"
            :tool-details="toolDetails"
            :uid="uid"
            @open-field-down="handleFieldDownClick"
            @update:search-list="(val: SearchItem[]) => searchList = val" />
          <template
            v-else-if="toolDetails?.tool_type === 'data_search'">
            <div>
              <div
                v-if="showQueryInput"
                class="top-search">
                <div class="top-search-title">
                  {{ t(dialogUsage.conditionTitle) }}
                </div>
                <bk-form
                  ref="formRef"
                  class="example"
                  form-type="vertical"
                  :model="searchFormData"
                  :rules="rules">
                  <div class="formref-item">
                    <bk-form-item
                      v-for="(item, index) in searchList"
                      v-show="item?.is_show !== false"
                      :key="index"
                      class="formref-item-item"
                      :property="item?.raw_name"
                      :required="isParamRequired(item?.required)">
                      <template #label>
                        <span
                          v-bk-tooltips="{
                            disabled: !item?.description && !item?.raw_name.replace(/(body|path|query)$/, ''),
                            content: item?.description || item?.raw_name.replace(/(body|path|query)$/, ''),
                          }">
                          {{ formItemLabel(item) }}
                        </span>
                      </template>
                      <tool-form-item
                        ref="formItemRef"
                        :data-config="item"
                        input-placeholder="请输入"
                        @change="(val:any) => handleFormItemChange(val, item)" />
                    </bk-form-item>
                  </div>
                </bk-form>
                <div v-if="source === ''">
                  <bk-button
                   
                    theme="primary"
                    @click.stop="submit" style="margin-right: var(--bk-theme-space-8)">
                    {{ dialogUsage.actionText }}
                  </bk-button>
                  <bk-button
                   
                    @click.stop="handleReset" style="margin-right: var(--bk-theme-space-8)">
                    重置
                  </bk-button>
                </div>
              </div>
              <div class="top-search">
                <div class="top-search-title">
                  {{ t(dialogUsage.resultTitle) }}
                </div>
                <div class="top-search-result">
                  <bk-loading :loading="isLoading">
                    <data-search-result
                      ref="dataSearchResultRef"
                      :get-tool-name-and-type="getToolNameAndType"
                      :max-height="dialogTableHeight"
                      remote-pagination
                      :risk-tool-params="riskToolParams"
                      :search-list="searchList"
                      :tool-details="toolDetails"
                      :uid="uid"
                      @handle-field-down-click="handleFieldDownClick" />
                  </bk-loading>
                </div>
              </div>
            </div>
          </template>

          <!-- bkVision工具 -->
          <bk-vision-result
            v-if="toolDetails?.tool_type === 'bk_vision'"
            ref="bkVisionResultRef"
            :drill-down-item-config="drillDownItemConfig"
            :drill-down-item-row-data="drillDownItemRowData"
            :is-drill-down-open="isDrillDownOpen"
            :risk-tool-params="riskToolParams"
            :search-list="searchList"
            :tool-details="toolDetails"
            :uid="uid" />
        </scroll-faker>
      </div>

      <div
        v-if="!isFullScreen"
        class="resize-handle"
        @mousedown="startResize" />
      <div
        v-if="!isFullScreen"
        class="resize-handle-left"
        @mousedown="startResizeLeft" />
    </template>
    <template #footer>
      <!-- <div
        v-if="!isFullScreen"
        class="resize-handle-top"
        @mousedown="startResizeBottom" /> -->
    </template>
  </bk-dialog>
</template>
<script setup lang='tsx'>
  import _ from 'lodash';
  import { computed, nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRouter } from 'vue-router';

  import ToolManageService from '@service/tool-manage';

  // import type { OutputFields } from '@model/tool/tool-detail';
  import ToolDetailModel from '@model/tool/tool-detail';

  import { clearDownstream } from '@views/tools/api-tool/selector-link';
  import { readUsageScene, usageCopy } from '@views/tools/api-tool/ui-extension';

  import ToolTips from '@components/show-tooltips-text/index.vue';

  import BkVisionResult from './bk-vision-result.vue';
  import DataSearchResult from './data-search-result.vue';
  import DialogHeader from './dialog-header.vue';
  import ToolContent from '../tool-content.vue';

  import useRequest from '@/hooks/use-request';
  import { getSceneSystemParams, getToolDetailScopeQuery } from '@/utils/assist/scene-system-params';
  import { getToolTypeMark } from '@/views/tools/tools-square/utils/tool-type-mark';
  import {
    getSearchItemDefaultValue,
    resolveSearchValueWithDefault,
  } from '@/views/tools/tools-square/utils/search-item-default';
  import { hasVisibleSearchParams, isParamRequired, isSearchFieldValueFilled } from '@/views/tools/tools-square/utils/tool-url-params';
  import ToolFormItem from '@/views/tools/tools-square/components/tool-form-item.vue';
  import { unpackInputVariables } from '@views/tools/api-tool/ui-extension';
  import { formatTimeRangeFieldLabel, isTimeRangeCategory } from '@/views/tools/tools-square/utils/time-range-value';

  interface TagItem {
    tag_id: string
    tag_name: string
    tool_count: number
    icon?: string;
  }
  interface SearchItem {
    value: any;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    default_value?: unknown;
    choices:Array<{
      key: string,
      name: string
    }>;
    disabled: boolean;
    is_show?: boolean;
    split_config?: {
      start_field?: string;
      end_field?: string;
    };
  }

  const formItemLabel = (item?: SearchItem) => {
    if (isTimeRangeCategory(item?.field_category)) {
      return formatTimeRangeFieldLabel(item)
        || item?.display_name
        || String(item?.raw_name || '').replace(/(body|path|query)$/, '');
    }
    return item?.display_name || String(item?.raw_name || '').replace(/(body|path|query)$/, '');
  };

  interface Props {
    tagsEnums: Array<TagItem>,
    source?: string,
    allToolsData: Array<ToolDetailModel>,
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
  interface tabsItem {
    uid: string;
    name: string;
  }

  interface Exposes {
    closeDialog: () => void,
    openDialog: (
      itemUid: string,  // 工具信息
      drillDownItem?: DrillDownItem, // 下钻信息
      drillDownItemRowData?: Record<string, string>, // 下钻table所在行信息
      activeUid?: string, // 多工具时，当前激活的工具信息
      isRiskToolParams?: Record<string, any>, // 风险工具参数
      preview?: boolean // 是否预览
    ) => void,
    initTabsValue: (tabs: Array<tabsItem>, id: string) => void;
  }
  interface Emits {
    (e: 'openFieldDown', drillDownItem: DrillDownItem, drillDownItemRowData: Record<string, any>, activeUid?: string): void;
    (e: 'close', val?: string): void;
  }

  const props = withDefaults(defineProps<Props>(), {
    source: '',
    isShowTags: false, // 是否显示标签
  });
  const emit = defineEmits<Emits>();
  const { t } = useI18n();

  const toolIconMap: Record<string, string> = {
    data_search: 'sqlxiao',
    bk_vision: 'bkvisonxiao',
    api: 'apixiao',
    smart_page: 'user',
  };

  const dialogHeaderRef = ref();
  const dialogIndex = ref(3000);
  const dialogWidth = ref('50%');
  const dialogHeight = ref('50vh');
  const dialogTableHeight = ref('300px');
  const isFullScreen = ref(false);
  const isShow = ref(false);
  const isPreview = ref<boolean | undefined>(false);
  const isDrillDownOpen = ref(false);
  const formItemRef = ref();

  const uid = ref('');
  const rules = ref({});
  const formRef = ref();
  const dataSearchResultRef = ref();
  const toolContentRef = ref<InstanceType<typeof ToolContent>>();
  const bkVisionResultRef = ref();

  const router = useRouter();
  const tabs = ref<Array<tabsItem>>([]);
  const drillDownItemConfig = ref<DrillDownItem['drill_config'][0]['config']>([]);
  const drillDownItemRowData = ref<Record<string, any>>({});
  const drillDownItem = ref<DrillDownItem>();

  const riskToolParams = ref<Record<string, any> | undefined>(undefined);
  const dialogUid = ref('');
  const isShowTags = ref(false);

  // 当前激活的工具
  const activeUid = ref('');

  const searchList = ref<SearchItem[]>([]);

  const searchFormData = computed(() => {
    const formData: Record<string, any> = {};
    searchList.value.forEach((item) => {
      formData[item.raw_name] = item.value;
    });
    return formData;
  });

  // API / SQL 工具在无参数或参数均不可见时，隐藏查询输入区域
  const showQueryInput = computed(() => hasVisibleSearchParams(searchList.value));

  const isLoading = computed(() => dataSearchResultRef.value?.isLoading || false);

  // 获取工具详情
  const buildFetchToolDetailParams = (toolUid: string) => ({
    uid: toolUid,
    ...getToolDetailScopeQuery(),
  });

  const {
    run: fetchToolsDetail,
    data: toolDetails,
  } = useRequest(ToolManageService.fetchToolsDetail, {
    defaultValue: new ToolDetailModel(),
    onSuccess: (data) => {
      uid.value = data.uid;

      if (data.tool_type === 'api' && !isFullScreen.value) {
        if (dialogWidth.value === '50%') dialogWidth.value = '1120px';
        if (dialogHeight.value === '50vh') {
          dialogHeight.value = `${Math.max(640, Math.round(window.innerHeight * 0.72))}px`;
        }
      }
      if (data.tool_type !== 'bk_vision') {
        // 创建弹框form
        createDialogContent(data);
      } else {
        // 下钻弹窗从其他工具切到 BKVision：清空沿用的表单值，报表只用当前工具的默认值与下钻映射
        if (isDrillDownOpen.value) {
          searchList.value = [];
        }
        // bkVision工具直接执行
        nextTick(() => {
          if (bkVisionResultRef.value) {
            bkVisionResultRef.value.executeTool();
          }
        });
      }

      setTimeout(() => {
        const modals = document.querySelectorAll('.tools-use-dialog .bk-modal-wrapper');

        // 遍历所有弹窗，只调整未被拖动过的弹窗位置
        Array.from(modals).reverse()
          .forEach((modal, index) => {
            const htmlModal = modal as HTMLElement;
            // 只调整未被拖动过的弹窗（没有transform样式）且不是第一个弹窗
            if (index > 0 && !htmlModal.style.transform) {
              htmlModal.style.left = `${50 - (index + 1) * 2}%`;
            }
          });
      }, 0);
    },
  });

  const dialogUsage = computed(() => (
    toolDetails.value?.tool_type === 'api'
      ? usageCopy(readUsageScene(toolDetails.value?.config, toolDetails.value?.display_purpose))
      : usageCopy('')
  ));

  // 点击头部标签(切换工具)
  const handleChangeTool = (TagItem: any) => {
    activeUid.value = TagItem.uid;

    drillDownItemConfig.value = drillDownItem.value?.drill_config
      .find(item => item.tool.uid === activeUid.value)?.config || [];

    fetchToolsDetail(buildFetchToolDetailParams(activeUid.value));
  };

  // 策略跳转
  const handlesStrategiesClick = (item: any) => {
    if (item?.strategies.length === 0) {
      return;
    }
    const sceneParams = getSceneSystemParams();
    const query: Record<string, string> = {
      strategy_id: item?.strategies.join(','),
    };
    // 携带场景信息
    if (sceneParams.scope_id) {
      query.scene_id = sceneParams.scope_id;
      query.scope_id = sceneParams.scope_id;
      query.scope_type = sceneParams.scope_type;
    } else if (sceneParams.scope_type) {
      query.scope_type = sceneParams.scope_type;
    }
    const url = router.resolve({
      name: 'strategyList',
      query,
    }).href;
    window.open(url, '_blank');
  };

  const tagContent = (tags: Array<string>) => {
    const tagNameList = props.tagsEnums.map((i:TagItem) => {
      if (tags.slice(3, tags.length).includes(i.tag_id)) {
        return i.tag_name;
      }
      return null;
    }).filter(e => e !== null);
    return tagNameList.join(',');
  };

  const getToolNameAndType = (uid: string): { name: string, type: string } => {
    const tool = props.allToolsData?.find(item => item.uid === uid);
    return tool ? {
      name: tool.name,
      type: tool.tool_type,
    } : {
      name: '',
      type: '',
    };
  };

  // 创建单元格渲染函数（公共函数）
  // eslint-disable-next-line max-len
  // const createRenderCell = (fieldItem: OutputFields) =>

  const handleClickDialog = () => {
    const isNewIndex = sessionStorage.getItem('dialogIndex');
    if (isNewIndex) {
      dialogIndex.value = Number(isNewIndex) + 1;
    } else {
      dialogIndex.value = dialogIndex.value + 1;
    }
    nextTick(() => {
      sessionStorage.setItem('dialogIndex', String(dialogIndex.value));
    });
  };

  const executeQuery = () => {
    formItemRef.value && formItemRef.value.forEach((item: any) => {
      item?.getData();
    });
    // 调用子组件的执行方法
    if (toolDetails.value?.tool_type === 'data_search' && dataSearchResultRef.value) {
      dataSearchResultRef.value.executeTool();
    }
  };

  const submit = () => {
    const missingRequired = searchList.value.some(item => (
      isParamRequired(item.required) && !isSearchFieldValueFilled(item)
    ));
    if (missingRequired) {
      formRef.value?.validate();
      return;
    }
    // 查询输入隐藏时无表单，直接执行查询
    if (!formRef.value) {
      executeQuery();
      return;
    }
    formRef.value.validate().then(() => {
      executeQuery();
    });
  };

  // 清空表单验证
  const handleReset = () => {
    isDrillDownOpen.value = false;
    drillDownItemConfig.value = [];
    drillDownItemRowData.value = {};

    // 检查 searchList.value 中的所有 value 是否为空
    const allValuesEmpty = searchList.value.every(item => item.value === null
      || (Array.isArray(item.value) && item.value.length === 0));
    if (allValuesEmpty) {
      return;
    }

    searchList.value = searchList.value.map(item => ({
      ...item,
      value: (item.field_category === 'person_select' || item.field_category === 'time_range_select') ? [] : null,
    }));

    if (formItemRef.value) {
      formItemRef.value.forEach((item: any) => {
        item?.resetValue();
      });
    }

    formRef.value?.clearValidate();
  };

  const handleFormItemChange = (val: any, item: SearchItem) => {
    const target = searchList.value.find(i => i.raw_name === item.raw_name);
    if (target) {
      if (_.isEqual(target.value, val)) {
        return;
      }
      target.value = val;
      const cleared = clearDownstream(searchList.value.map(row => ({ ...row })), item.raw_name);
      searchList.value = cleared;
      nextTick(() => {
        formItemRef.value?.forEach((formItem: any, index: number) => {
          formItem?.setData(cleared[index]?.value);
        });
      });
    }
  };

  // 获取表单项的默认值（使用后端合并后的 default_value）
  const getSearchItemDefaultValueFromItem = (item: any) => getSearchItemDefaultValue(item);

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

  // 创建弹窗内容
  const createDialogContent = (currentToolDetail: ToolDetailModel) => {
    // 构造form-item
    const createSearchItem = (item: any) => ({
      ...item,
      value: getSearchItemDefaultValueFromItem(item),
      required: item.required,
      disabled: props.source === 'risk' && (toolDetails.value?.tool_type === 'data_search' || toolDetails.value?.tool_type === 'api'),
    });

    const inputVariables = unpackInputVariables(
      currentToolDetail.config.input_variable || [],
      currentToolDetail.config,
    );
    // 非下钻
    if (!isDrillDownOpen.value) {
      searchList.value = inputVariables.map(createSearchItem);
    } else {
      // 下钻填充值
      if (!drillDownItemConfig.value
        || drillDownItemConfig.value.length === 0) {
        return;
      }

      // 创建配置项的映射表
      const configMap = new Map();
      drillDownItemConfig.value.forEach((configItem) => {
        configMap.set(configItem.source_field, configItem);
      });

      // 一次性完成映射
      searchList.value = inputVariables.map((item: any) => {
        const searchItem = createSearchItem(item);
        const configItem = configMap.get(searchItem.raw_name);
        if (!configItem) return searchItem;
        // 字段引用未选择目标字段（空串 / null）：按未映射变量处理，保留默认值
        if (configItem.target_value_type !== 'fixed_value' && !configItem.target_value) return searchItem;

        // 动态值处理逻辑
        let dynamicValue = '';
        if (configItem.target_value_type !== 'fixed_value') {
          // 如果target_value是类似'data.risk_id'，则需要把target_value作为json_path
          if (configItem.target_value.includes('.')) {
            dynamicValue = extractDataByPath(drillDownItemRowData.value, configItem.target_value);
          } else if (configItem.target_field_type === 'basic' || !configItem.target_field_type) {
            // 从根对象取值
            dynamicValue = drillDownItemRowData.value?.[configItem.target_value] ?? searchItem.value;
          } else {
            // 从event_data对象取值
            dynamicValue = drillDownItemRowData.value?.event_data?.[configItem.target_value] ?? searchItem.value;
          }
        }

        const resolvedValue = configItem.target_value_type === 'fixed_value'
          ? configItem.target_value
          : dynamicValue;

        return {
          ...searchItem,
          value: resolveSearchValueWithDefault(resolvedValue, searchItem),
        };
      });
    }

    nextTick(() => {
      // 判断每个字段是否有值（不可见参数视为已满足）
      const validateField = (field: any) => {
        if (field.is_show === false) {
          return true;
        }
        if (!isParamRequired(field.required)) {
          return true;
        }
        return isSearchFieldValueFilled(field);
      };

      const isValid = props.source
        ? searchList.value.map(e => (isParamRequired(e.required) ? validateField(e) : true)).every(e => e)
        : searchList.value.every(validateField);
      const shouldQuery = !showQueryInput.value || isValid;

      if (currentToolDetail.tool_type === 'api') {
        let tries = 0;
        const applyApiContent = () => {
          if (!toolContentRef.value && tries < 5) {
            tries += 1;
            nextTick(applyApiContent);
            return;
          }
          toolContentRef.value?.setFormItemData(searchList.value);
          if (shouldQuery) {
            toolContentRef.value?.armAutoQuery();
            nextTick(() => toolContentRef.value?.submit());
          }
        };
        applyApiContent();
        return;
      }

      if (formItemRef.value) {
        // form-item赋值
        formItemRef.value.forEach((item: any, index: number) => {
          item?.setData(searchList.value[index].value);
        });
        nextTick(() => {
          formRef.value?.clearValidate();
        });
      }

      // 无可见查询参数，或校验通过时自动查询
      if (shouldQuery) {
        submit();
      }
    });
  };


  // 下钻点击
  const handleFieldDownClick = (
    drillDownItem: DrillDownItem,
    drillDownItemRowData: Record<string, any>,
    activeUid?: string,
  ) => {
    emit('openFieldDown', drillDownItem, drillDownItemRowData, activeUid);
  };

  // 打开弹窗
  const handleOpenDialog = async (
    itemUid: string,
    isDrillDownItem?: DrillDownItem,
    isDrillDownItemRowData?: Record<string, any>,
    isActiveUid?: string,
    isRiskToolParams?: Record<string, any>,
    preview?: boolean,
  ) => {
    // 是否预览 （暂时用不上）
    isPreview.value = preview;
    isShow.value = true;
    dialogUid.value = itemUid;
    riskToolParams.value = isRiskToolParams;

    // 多工具下钻
    if (itemUid.includes('&')) {
      const uids = itemUid.split('&');

      // 默认激活第一个
      activeUid.value = isActiveUid || uids[0];

      // 创建tabs列表
      const tabs = uids.map(uid => ({
        uid,
        name: getToolNameAndType(uid).name,
      }));

      // 如果tabs列表长度大于1，则显示tabs
      if (tabs.length > 1) {
        isShowTags.value = true;
        nextTick(() => {
          dialogHeaderRef.value.initTabsValue(tabs, activeUid.value);
        });
      }
    } else {
      activeUid.value = itemUid;
    }

    // dialog层级
    const isNewIndex = sessionStorage.getItem('dialogIndex');
    if (isNewIndex) {
      dialogIndex.value = Number(isNewIndex) + 1;
    }
    nextTick(() => {
      sessionStorage.setItem('dialogIndex', String(dialogIndex.value));
    });

    // 下钻
    if (isDrillDownItem && isDrillDownItemRowData) {
      // 是否下钻
      isDrillDownOpen.value = true;

      // 下选节点
      drillDownItem.value = isDrillDownItem;

      // 下选节点drill_config的config
      drillDownItemConfig.value = isDrillDownItem?.drill_config
        .find(item => item.tool.uid === activeUid.value)?.config || [];

      // 下钻节点所在行数据
      drillDownItemRowData.value = isDrillDownItemRowData;
    }

    // 获取工具详情
    fetchToolsDetail(buildFetchToolDetailParams(activeUid.value));
  };

  // 关闭弹窗
  const handleCloseDialog = () => {
    // 先关窗，避免重置逻辑异常导致叉号点了没反应
    const uid = dialogUid.value;
    isShow.value = false;
    dialogWidth.value = '50%';
    dialogHeight.value = '50vh';
    isFullScreen.value = false;
    try {
      handleReset();
      toolContentRef.value?.resetApiGroupData();
      bkVisionResultRef.value?.closeBK();
    } finally {
      emit('close', uid);
    }
  };

  watch(() => isFullScreen.value, (val) => {
    nextTick(() => {
      // eslint-disable-next-line no-nested-ternary
      dialogTableHeight.value = val ? (window.innerHeight >= 900 ? `${window.innerHeight * 0.57}px` : '40%') : '300px';
      // eslint-disable-next-line no-nested-ternary
      dialogHeight.value = isFullScreen.value ? (window.innerHeight >= 900 ? `${window.innerHeight * 0.85}px` : `${window.innerHeight * 0.60}px`) : `${window.innerHeight * 0.50}px`;
    });
  });

  // 添加边框拖动逻辑
  const startResize = (e: MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = parseInt(dialogWidth.value, 10);
    const minWidth = window.innerWidth * 0.5; // 最小宽度为屏幕宽度的50%

    const onMouseMove = (moveEvent: MouseEvent) => {
      const dx = moveEvent.clientX - startX;
      const newWidth = Math.max(minWidth, startWidth + dx); // 确保宽度不小于minWidth
      dialogWidth.value = `${newWidth}px`;
    };

    const onMouseUp = () => {
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    };

    document.addEventListener('mousemove', onMouseMove);
    document.addEventListener('mouseup', onMouseUp);
  };

  // 添加左边框拖动逻辑
  const startResizeLeft = (e: MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = parseInt(dialogWidth.value, 10);
    const minWidth = window.innerWidth * 0.5; // 最小宽度为屏幕宽度的50%

    const onMouseMove = (moveEvent: MouseEvent) => {
      const dx = startX - moveEvent.clientX; // 向左拖动时dx为正
      const newWidth = Math.max(minWidth, startWidth + dx); // 确保宽度不小于minWidth
      dialogWidth.value = `${newWidth}px`;
    };

    const onMouseUp = () => {
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    };

    document.addEventListener('mousemove', onMouseMove);
    document.addEventListener('mouseup', onMouseUp);
  };

  // 添加底部边框拖动逻辑
  /*  const startResizeBottom = (e: MouseEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const startHeight = parseInt(dialogHeight.value, 10);
    const startTableHeight = parseInt(dialogTableHeight.value, 10);
    const minHeight = window.innerHeight * 0.5; // 对话框最小高度为屏幕高度的50%
    const minTableHeight = 300; // 表格最小高度为300px

    const onMouseMove = (moveEvent: MouseEvent) => {
      const dy = moveEvent.clientY - startY;
      const newHeight = Math.max(minHeight, startHeight + dy); // 确保对话框高度不小于minHeight
      dialogHeight.value = `${newHeight}px`;
      // 同步更新表格高度，确保不小于minTableHeight
      const newTableHeight = Math.max(minTableHeight, startTableHeight + dy);
      dialogTableHeight.value = `${newTableHeight - 20}px`;
    };

    const onMouseUp = () => {
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    };

    document.addEventListener('mousemove', onMouseMove);
    document.addEventListener('mouseup', onMouseUp);
  }; */

  defineExpose<Exposes>({
    closeDialog() {
      handleCloseDialog();
    },
    openDialog(itemUid, drillDownItem, drillDownItemRowData, activeUid, isRiskToolParams, preview) {
      handleOpenDialog(itemUid, drillDownItem, drillDownItemRowData, activeUid, isRiskToolParams, preview);
    },
    initTabsValue(tabs: Array<tabsItem>, id: string) {
      nextTick(() => {
        dialogHeaderRef.value.initTabsValue(tabs, id);
      });
    },
  });

</script>

<style scoped lang="postcss">
/* 添加边框拖动样式 */
.resize-handle {
  position: absolute;
  right: 0;
  bottom: 0;
  z-index: 20001;
  width: 10px;
  height: 100%;
  cursor: ew-resize;
  opacity: 50%;
}

.resize-handle-left {
  position: absolute;
  bottom: 0;
  left: 0;
  z-index: 20001;
  width: 10px;
  height: 100%;
  cursor: ew-resize;
  opacity: 50%;
}

.resize-handle-top {
  position: absolute;
  bottom: 0;
  z-index: 20001;
  width: 100%;
  height: 10px;
  cursor: ns-resize;
  opacity: 50%;
}

.dialog-tool {
  padding-left: var(--bk-theme-space-24);

  /* width: 100%; */
  background: var(--bk-theme-table-header-bg);
}

.header {
  display: flex;
  padding: 0 var(--bk-theme-space-24);

  /* 与 .bk-modal-close（32×32、top:6px）同尺寸居中，避免最大化图标贴顶看起来偏高 */
  .header-left {
    position: absolute;
    top: 6px;
    right: 40px;
    z-index: 20002;
    display: flex;
    width: 32px;
    height: 32px;
    align-items: center;
    justify-content: center;

    .full-screen-img {
      width: 12.2px;
      height: 12.2px;
      cursor: pointer;
    }
  }

  .top-left-icon {
    width: 48px;
    height: 48px;
    border-radius: var(--bk-theme-tag-radius);
  }

  .top-right {
    display: flex;

    .top-right-box {
      margin-left: var(--bk-theme-space-4);

      .top-right-title {
        display: flex;
        width: 100%;
        overflow: hidden;
        font-size: 16px;
        font-weight: 700;
        line-height: 24px;
        letter-spacing: 0;
        color: var(--bk-theme-text-strong);
        text-overflow: ellipsis;
        white-space: nowrap;
        align-items: center;

        .top-right-name {
          display: inline-block;
          max-width: 300px;
          margin-right: var(--bk-theme-space-4);
          overflow: hidden;
          text-overflow: ellipsis;
          align-items: center;
        }

        .desc-tag {
          margin-right: var(--bk-theme-space-4);
          font-size: 12px;
          font-weight: 500;
          line-height: 22px;
          color: var(--bk-theme-text-default);
          text-align: left
        }

        .desc-tag-info {
          color: var(--bk-theme-color-brand-1);
          cursor: pointer;
        }
      }

      .top-right-desc {
        font-size: 14px;
        line-height: 22px;
        letter-spacing: 0;
        color: var(--bk-theme-text-strong);
      }
    }

  }
}

.panel {
  min-height: 50vh;
}

.top-line {
  width: 100%;
  height: 1px;
  margin-top: var(--bk-theme-space-12);background: var(--bk-theme-border-default);
}

.is-api-tool {
  background: var(--bk-theme-surface-page);
}

.is-api-tool :deep(.tool-content-root) {
  height: auto;
  padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
}

.top-search {
  margin-top: var(--bk-theme-space-32);

  .top-search-title {
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    letter-spacing: 0;
    color: var(--bk-theme-text-strong);
  }

  .top-search-result {
    position: relative;
    height: auto;
    padding-right: var(--bk-theme-space-16);
    margin-top: var(--bk-theme-space-12);

    .top-search-table-title {
      margin-bottom: var(--bk-theme-space-8);
      font-size: 12px;
      line-height: 20px;
      letter-spacing: 0;
      color: var(--bk-theme-text-strong);
    }
  }

  .example {
    margin-top: var(--bk-theme-space-12);

    .formref-item {
      display: flex;
      flex-wrap: wrap;

      .formref-item-item {
        width: 300px;
        margin-right: var(--bk-theme-space-16);
      }
    }
  }

  .list-data {
    margin-top: var(--bk-theme-space-12);
  }
}

:deep(.bk-table .bk-table-head .col-resize-drag) {
  background-color: var(--bk-theme-table-header-bg);
}
</style>
<style lang="postcss">
.tools-use-dialog {
  .bk-modal-body {
    border-radius: 16px 16px 8px 8px;

    .bk-dialog-tool {
      /* 保留拖拽条，但避开右上角关闭按钮热区，避免盖住叉号导致无法关闭 */
      right: 48px;
      height: 18px;
    }

    .bk-dialog-header {
      padding: 0;
    }

    .bk-modal-close {
      z-index: 20002;
    }
  }

  .bk-card {
    margin-bottom: var(--bk-theme-space-16);

    .bk-card-head {
      height: 32px;
      line-height: 32px;
      background-color: var(--bk-theme-surface-muted);
    }

    .bk-card-body {
      padding: 0 var(--bk-theme-space-16);
      background-color: var(--bk-theme-table-header-bg);
    }

    .card-content {
      padding: var(--bk-theme-space-16) 0;
    }
  }

}
</style>
