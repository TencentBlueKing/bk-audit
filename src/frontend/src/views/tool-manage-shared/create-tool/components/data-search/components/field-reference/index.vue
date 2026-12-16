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
  <audit-sideslider
    ref="sidesliderRef"
    v-model:isShow="showEditSql"
    class="field-reference-sideslider"
    show-footer
    show-footer-slot
    :title="t('配置数据下钻')"
    width="1100"
    @update:is-show="handleUpdateIsShow">
    <template #header>
      <div class="flex custom-title" style="margin-right: var(--bk-theme-space-24)">
        <span> {{ t('配置数据下钻') }}</span>
        <div class="line" />
        <span style="font-size: 12px; color: #979ba5;">
          {{ t('引用已配置工具，对当前字段进行解释或下钻；比如：字段为 username，可配置根据 oa 查询用户 hr 详细信息的工具，即可在字段位置直接下探查看。') }}
        </span>
      </div>
    </template>
    <audit-form
      ref="formRef"
      class="field-reference-form"
      form-type="vertical"
      :model="formData">
      <div class="tool-select-row">
        <bk-form-item
          error-display-type="tooltips"
          :label="t('选择工具')"
          label-width="160"
          property="selectTool"
          required
          style="flex: 1;">
          <bk-loading
            :loading="isToolLoading"
            style="width: 100%;">
            <bk-select
              ref="selectToolRef"
              v-model="formData.selectTool"
              class="bk-select"
              display-key="name"
              filterable
              id-key="id"
              multiple
              multiple-mode="tag"
              :remote-method="handleRemoteMethod"
              @change="handleSelectTool">
              <template #tagRender="{ value, label }">
                {{ getToolName(value) || label }}
              </template>
              <template v-if="flatToolList">
                <bk-option
                  v-for="child in flatToolOptions"
                  :id="child.id"
                  :key="child.id"
                  :name="child.name">
                  <span>{{ child.name }}</span>
                  <span
                    style=" padding: 2px; margin-left: 4px;background: #f0f1f5; border-radius: 2px;">
                    {{ toolTypeMap[child.tool_type as keyof typeof toolTypeMap] }}
                  </span>
                </bk-option>
              </template>
              <template v-else>
                <template
                  v-for="(item, index) in toolCascaderList"
                  :key="index">
                  <bk-option-group
                    collapsible
                    :label="item.name">
                    <bk-option
                      v-for="(child, childIndex) in item.children"
                      :id="child.id"
                      :key="childIndex"
                      :name="child.name">
                      <span>{{ child.name }}</span>
                      <span
                        style=" padding: 2px; margin-left: 4px;background: #f0f1f5; border-radius: 2px;">
                        {{ toolTypeMap[child.tool_type as keyof typeof toolTypeMap] }}
                      </span>
                    </bk-option>
                  </bk-option-group>
                </template>
              </template>
              <template #extension>
                <div class="create-tool-group">
                  <router-link
                    class="create_tool-group"
                    target="_blank"
                    :to="{
                      name: createRouteName,
                      query: {
                        scene_id: route.query.scene_id,
                        scope_id: route.query.scope_id,
                        scope_type: route.query.scope_type,
                      },
                    }">
                    <audit-icon
                      style="font-size: 14px;color: #3a84ff;"
                      type="plus-circle" />
                    {{ t('新建工具') }}
                  </router-link>
                </div>
                <div
                  class="refresh"
                  @click="refreshToolList">
                  <audit-icon
                    v-if="isToolLoading"
                    class="rotate-loading"
                    svg
                    type="loading" />
                  <template v-else>
                    <audit-icon
                      type="refresh" />
                    {{ t('刷新') }}
                  </template>
                </div>
              </template>
            </bk-select>
          </bk-loading>
        </bk-form-item>
        <bk-button
          class="tool-open-link"
          :disabled="formData.selectTool.length === 0"
          text
          theme="primary"
          @click="handleOpenTool" style="margin-left: var(--bk-theme-space-16)">
          {{ t('去使用') }}
          <audit-icon
            class="tool-open-link-icon"
            type="jump-link" />
        </bk-button>
      </div>

      <!-- 多工具配置 -->
      <vuedraggable
        v-if="formData.tools.length > 0"
        item-key="tool.uid"
        :list="formData.tools">
        <template #item="{ element: toolConfig, index: toolIndex }">
          <div class="filed-wrapper">
            <bk-form-item
              error-display-type="tooltips"
              label=""
              label-width="0"
              :property="`tools.${toolIndex}.tool`">
              <audit-collapse-panel
                is-active>
                <template #label="{ isCollapseActive, handleClick }">
                  <div
                    class="field-title"
                    @click="handleClick">
                    <audit-icon
                      v-bk-tooltips="{
                        content: t('拖动调整顺序'),
                      }"
                      class="field-drag-icon"
                      type="move"
                      @click.stop />
                    <div style="margin-right: 12px;">
                      <audit-icon :type="isCollapseActive ? 'angle-fill-down' : 'angle-fill-rignt'" />
                    </div>
                    <div style="flex: 1">
                      <span style="font-weight: 700;">{{ getToolName(toolConfig.tool.uid) }}</span>
                    </div>
                  </div>
                  <div class="field-title-icon">
                    <audit-icon
                      class="field-title-icon-item"
                      type="delete"
                      @click="handleDeleteTool(toolConfig)" />
                  </div>
                </template>
                <!-- 非必填：空则回退工具名；勿加 required，避免父级 is-required 把星号带到此 label -->
                <bk-form-item
                  :label="t('下钻按钮名称')"
                  label-width="160"
                  :property="`tools.${toolIndex}.drill_name`"
                  :required="false">
                  <bk-input
                    v-model="formData.tools[toolIndex].drill_name"
                    :placeholder="t('未填写时将使用工具名称作为下钻按钮名称')" />
                </bk-form-item>
                <div class="field-list">
                  <div
                    v-if="toolConfig.config.length"
                    class="field-column-labels">
                    <div class="field-key">
                      {{ t('输入字段') }}
                    </div>
                    <div class="field-reference-type">
                      {{ t('引用方式') }}
                    </div>
                    <div class="field-value">
                      {{ t('结果字段') }}
                    </div>
                    <div class="field-value-suffix is-placeholder">
                      {{ t('的值作为输入') }}
                    </div>
                  </div>
                  <div
                    v-for="(item, index) in toolConfig.config"
                    :key="index"
                    class="field-item">
                    <div class="field-key">
                      <div class="field-display">
                        {{ getFieldDisplayName(toolConfig.tool.uid, item.source_field) }}
                      </div>
                    </div>
                    <div class="field-reference-type">
                      <bk-select
                        v-model="item.target_value_type"
                        :clearable="false"
                        :disabled="isOnlyFixedValue(toolConfig.tool.uid, item.source_field)"
                        :filterable="false"
                        :input-search="false"
                        @change="() => handleTypeChange(Number(toolIndex), Number(index))">
                        <bk-option
                          v-for="(typeItem, typeIndex) in getAvailableReferenceTypeList(
                            toolConfig.tool.uid, item.source_field
                          )"
                          :id="typeItem.id"
                          :key="typeIndex"
                          :name="typeItem.name" />
                      </bk-select>
                    </div>
                    <!-- 校验 -->
                    <bk-form-item
                      class="field-value"
                      error-display-type="tooltips"
                      label=""
                      label-width="0"
                      :property="`tools.${toolIndex}.config.${index}.target_value`"
                      :required="
                        toolInputVariableMap.get(toolConfig.tool.uid)?.get(item.source_field)?.required || false
                      "
                      style="margin-bottom: 0;">
                      <div
                        v-if="item.target_value_type === 'field'">
                        <bk-select
                          :ref="(el: any) => setTargetValueSelectRef(el, Number(toolIndex), Number(index))"
                          v-bk-tooltips="{
                            content: getSelectedFieldDisplayName(Number(toolIndex), Number(index)),
                            disabled: !item.target_value,
                            placement: 'top',
                          }"
                          class="bk-select field-target-select"
                          custom-content
                          display-key="label"
                          id-key="raw_name"
                          :placeholder="t('请选择引用的结果字段')"
                          :popover-options="{
                            placement: 'top',
                          }"
                          @clear="handleTargetValueClear(Number(toolIndex), Number(index))">
                          <bk-tree
                            :check-strictly="false"
                            children="children"
                            :data="localOutputFields"
                            expand-all
                            :selected="getTreeSelectedValue(Number(toolIndex), Number(index))"
                            @node-click="(data: LocalOutputFields) =>
                              handleTargetValueChange(data, Number(toolIndex), Number(index))">
                            <template #nodeType="node">
                              <show-tooltips-text
                                v-if="(node.isChild && node.children.length === 0) || !node.isChild"
                                class="field-target-node-text"
                                :data="getOutputFieldDisplayName(node)"
                                placement="top" />
                            </template>
                          </bk-tree>
                        </bk-select>
                      </div>
                      <div
                        v-else
                        style="border: none;">
                        <!-- 不同前端类型 -->
                        <tool-form-item
                          v-if="toolInputVariableMap.get(toolConfig.tool.uid)?.has(item.source_field)"
                          :data-config="toolInputVariableMap
                            .get(toolConfig.tool.uid)?.get(item.source_field) as SearchItem"
                          origin-model
                          :target-value="item.target_value"
                          @change="(val:any) => handleFormItemChange(val, Number(toolIndex), Number(index))" />
                      </div>
                    </bk-form-item>
                    <div
                      class="field-value-suffix"
                      :class="{ 'is-placeholder': item.target_value_type !== 'field' }">
                      {{ t('的值作为输入') }}
                    </div>
                  </div>
                </div>
              </audit-collapse-panel>
            </bk-form-item>
          </div>
        </template>
      </vuedraggable>
    </audit-form>
    <template #footer>
      <bk-button
        class="w88"
        theme="primary"
        @click="handleSubmit">
        {{ t('确定') }}
      </bk-button>
      <bk-button
       
        @click="closeDialog" style="margin-left: var(--bk-theme-space-8)">
        {{ t('取消') }}
      </bk-button>
    </template>
  </audit-sideslider>
</template>
<script setup lang="ts">
  import _ from 'lodash';
  import { computed, nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import { useToolManageContext } from '@views/tool-manage-shared/context';
  import Vuedraggable from 'vuedraggable';

  import ToolManageService from '@service/tool-manage';

  import ToolDetailModel from '@model/tool/tool-detail';

  // import AlternativeField from './alternative-field.vue';
  // import SelectMapValue from './select-map-value.vue';
  import AuditCollapsePanel from '@/components/audit-collapse-panel/index.vue';
  import ShowTooltipsText from '@/components/show-tooltips-text/index.vue';
  import ToolFormItem from '@/views/tools/tools-square/components/tool-form-item.vue';

  interface SearchItem {
    // value: string;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    drillTooltip?: string;
    choices:Array<{
      key: string,
      name: string
    }>;
  }

  interface LocalOutputFields {
    raw_name: string;
    display_name: string;
    name?: string;
    json_path?: string;
    target_field_type?: string;
    description?: string;
    children?: LocalOutputFields[];
  }

  interface Emits {
    (e: 'submit', data: FormData['tools']): void;
    (e: 'openTool', value: string): void;
    (e: 'refresh-tool-list'): void;
  }

  interface Props {
    outputFields: Array<Record<string, any>>;
    newToolName?: string;
    allToolsData: Array<ToolDetailModel>;
    tagData: Array<{
      tag_id: string
      tag_name: string;
      tool_count: number;
    }>;
    /** 工具下拉平铺展示，不按标签分组 */
    flatToolList?: boolean;
  }

  interface Expose {
    setFormData: (data: FormData['tools']) => Promise<void>;
    setActiveFieldName: (fieldName: string) => void;
  }

  interface ToolCascaderItem {
    id: string;
    name: string;
    children: Array<{
      id: string;
      name: string;
      tool_type: string;
      version: number;
    }>;
  }

  interface ToolConfig {
    tool: {
      uid: string;
      version: number;
    };
    config: Array<{
      source_field: string;
      target_value_type: string;
      target_value: string;
      target_field_type: string;
      description: string;
    }>;
    drill_name: string;
  }

  interface FormData {
    tools: Array<ToolConfig>;
    selectTool: Array<string>;
  }

  const props =  defineProps<Props>();

  const emit = defineEmits<Emits>();

  const activeFieldName = ref<string>('');

  const route = useRoute();
  const router = useRouter();
  const { createRouteName } = useToolManageContext();
  const toolTypeMap = ref<Record<string, string>>({
    data_search: 'SQL',
    api: 'API',
    bk_vision: 'BKVision',
  });

  const { t } = useI18n();

  const showEditSql = defineModel<boolean>('showFieldReference', {
    required: true,
  });

  const formRef = ref();
  const selectToolRef = ref();
  // 使用 Map 存储 select ref，key 为 `${toolIndex}_${configIndex}`
  const targetValueSelectMap = new Map<string, any>();
  const setTargetValueSelectRef = (el: any, toolIndex: number, configIndex: number) => {
    const key = `${toolIndex}_${configIndex}`;
    if (el) {
      targetValueSelectMap.set(key, el);
    } else {
      targetValueSelectMap.delete(key);
    }
  };
  const localOutputFields = ref<Array<LocalOutputFields>>([]);

  const referenceTypeList = ref([{
    id: 'field',
    name: t('直接引用'),
  }, {
    id: 'fixed_value',
    name: t('固定值填充'),
  }]);

  // 根据字段的 field_category 获取可用的类型列表
  const getAvailableReferenceTypeList = (toolUid: string, sourceField: string) => {
    const fieldInfo = toolInputVariableMap.value.get(toolUid)?.get(sourceField);
    // 如果是 time_range_select，只能选择固定值填充
    if (fieldInfo?.field_category === 'time_range_select') {
      return referenceTypeList.value.filter(item => item.id === 'fixed_value');
    }
    return referenceTypeList.value;
  };

  // 检查字段是否只能使用固定值填充
  const isOnlyFixedValue = (toolUid: string, sourceField: string) => {
    const fieldInfo = toolInputVariableMap.value.get(toolUid)?.get(sourceField);
    return fieldInfo?.field_category === 'time_range_select';
  };

  const toolCascaderList = ref<Array<ToolCascaderItem>>([]);

  const flatToolOptions = computed(() => toolCascaderList.value.flatMap(group => group.children));

  const isToolLoading = ref(true);

  const formData = ref<FormData>({
    tools: [],
    selectTool: [],
  });

  const toolsDetailData = ref<Map<string, ToolDetailModel>>(new Map());

  // 创建工具输入变量的映射，避免在模板中重复查找
  const toolInputVariableMap = computed(() => {
    const map = new Map<string, Map<string, SearchItem>>();
    toolsDetailData.value.forEach((toolDetail, uid) => {
      if (toolDetail.config?.input_variable) {
        const fieldMap = new Map<string, SearchItem>();
        toolDetail.config.input_variable.forEach((item) => {
          fieldMap.set(item.raw_name, item);
        });
        map.set(uid, fieldMap);
      }
    });
    return map;
  });


  const fetchToolsDetail = async (uid: string) => {
    try {
      const result = await ToolManageService.fetchToolsDetail({ uid });
      const next = new Map(toolsDetailData.value);
      next.set(String(uid), result);
      toolsDetailData.value = next;
      return result;
    } catch (error) {
      return new ToolDetailModel();
    }
  };

  // 优先用工具详情名称，列表未命中时不要回退成 UID
  const getToolName = (uid: string) => {
    if (!uid) {
      return '';
    }
    const key = String(uid);
    const fromDetail = toolsDetailData.value.get(key)?.name;
    if (fromDetail) {
      return fromDetail;
    }
    const fromList = props.allToolsData.find(item => String(item.uid) === key)?.name;
    if (fromList) {
      return fromList;
    }
    const fromCascader = toolCascaderList.value
      .flatMap(group => group.children || [])
      .find(child => String(child.id) === key)?.name;
    return fromCascader || uid;
  };

  const syncSelectedToolTags = () => {
    nextTick(() => {
      if (!selectToolRef.value) {
        return;
      }
      selectToolRef.value.selected = formData.value.tools.map((toolConfig) => {
        const { uid } = toolConfig.tool;
        return {
          value: uid,
          label: getToolName(uid),
        };
      });
    });
  };

  // 处理单个工具详情的对比逻辑
  const processToolDetailComparison = (toolConfig: ToolConfig, toolDetail: ToolDetailModel): ToolConfig => {
    if (!toolDetail.config?.input_variable) return toolConfig;

    // 获取当前配置中已存在的字段映射
    const existingConfigMap = new Map(toolConfig.config.map(item => [item.source_field, item]));

    // 按照工具详情中的 input_variable 顺序重新构建配置
    const orderedConfig: Array<{
      source_field: string;
      target_value_type: string;
      target_value: string;
      target_field_type: string;
      description: string;
    }> = [];

    toolDetail.config.input_variable.forEach((item) => {
      // 如果当前字段已存在于配置中，保留原有配置
      if (existingConfigMap.has(item.raw_name)) {
        orderedConfig.push(existingConfigMap.get(item.raw_name)!);
      } else {
        // 如果当前字段尚未存在于配置中，则添加新配置项
        // time_range_select 类型只能使用固定值填充
        const defaultType = item.field_category === 'time_range_select' ? 'fixed_value' : 'field';
        orderedConfig.push({
          source_field: item.raw_name,
          target_value_type: defaultType,
          target_value: '',  // 初始化为空值
          target_field_type: '', // 初始化为空值
          description: item.description,
        });
      }
    });

    // 如果activeFieldName不为空，orderedConfig只有一项，target_value为空，则设置为activeFieldName
    if (activeFieldName.value && orderedConfig.length === 1 && orderedConfig[0].target_value === '') {
      orderedConfig[0].target_value = activeFieldName.value;
    }

    // 返回更新后的配置，按照 detail 的顺序排列
    return {
      ...toolConfig,
      config: orderedConfig,
      tool: {
        ...toolConfig.tool,
        version: toolDetail.version !== toolConfig.tool.version ? toolDetail.version : toolConfig.tool.version,
      },
    };
  };

  const resetFormData = () => {
    formData.value.tools = [];
    formData.value.selectTool = [];
    toolsDetailData.value = new Map();
    activeFieldName.value = '';
  };

  const handleSelectTool = async (value: string[]) => {
    // 批量处理多个工具选择
    if (value.length > 0) {
      // 获取当前选择的工具 UID 列表
      const selectedToolUids = value;

      const currentToolUids = formData.value.tools.length > 0
        ? formData.value.tools.map(toolConfig => toolConfig.tool.uid)
        : [];

      // 找出需要添加的工具（新选择的工具）
      const toolsToAdd = selectedToolUids.filter(uid => !currentToolUids.includes(uid));

      // 找出需要移除的工具（取消选择的工具）
      const toolsToRemove = currentToolUids.filter(uid => !selectedToolUids.includes(uid));

      // 移除取消选择的工具
      if (toolsToRemove.length > 0) {
        formData.value.tools = formData.value.tools.filter(toolConfig => !toolsToRemove.includes(toolConfig.tool.uid));
        const next = new Map(toolsDetailData.value);
        toolsToRemove.forEach((uid) => {
          next.delete(uid);
          next.delete(String(uid));
        });
        toolsDetailData.value = next;
      }

      // 添加新选择的工具
      if (toolsToAdd.length > 0) {
        for (const toolUid of toolsToAdd) {
          const tool = props.allToolsData.find(item => String(item.uid) === String(toolUid));
          const toolDetail = await fetchToolsDetail(toolUid);
          if (!tool && !toolDetail?.config) {
            continue;
          }

          // 创建工具配置
          const toolConfig: ToolConfig = {
            tool: {
              uid: tool?.uid || toolUid,
              version: tool?.version || toolDetail.version,
            },
            config: [],
            drill_name: '',
          };

          // 为每个输入变量创建配置项
          if (toolDetail.config?.input_variable) {
            // 如果activeFieldName不为空，input_variable只有一项，target_value为activeFieldName
            toolDetail.config.input_variable.forEach((item) => {
              // time_range_select 类型只能使用固定值填充
              const defaultType = item.field_category === 'time_range_select' ? 'fixed_value' : 'field';
              toolConfig.config.push({
                source_field: item.raw_name,
                target_value_type: defaultType,
                target_value: toolDetail.config.input_variable.length === 1 ? activeFieldName.value : '',
                target_field_type: '',
                description: item.description,
              });
            });
          }

          formData.value.tools.push(toolConfig);
        }
      }

      // formRef.value?.validate();
    } else {
      resetFormData();
    }
    nextTick(() => {
      syncSelectedToolTags();
    });
  };

  const refreshToolList = () => {
    isToolLoading.value = true;
    // 刷新后会触发 props.allToolsData 的 watch，自动重建列表
    emit('refresh-tool-list');
  };

  // 获取字段显示名称
  const getFieldDisplayName = (toolUid: string, sourceField: string) => {
    const fieldMap = toolInputVariableMap.value.get(toolUid);
    // 如果sourceField 结尾是 body、path、query，显示时去掉结尾
    let cleanedField = sourceField.replace(/(body|path|query)$/, '');
    // 特殊处理：end_timestart_time 转换成 start_time/end_time
    if (cleanedField === 'end_timestart_time') {
      cleanedField = 'start_time/end_time';
    }
    if (fieldMap && fieldMap.has(sourceField)) {
      const fieldInfo = fieldMap.get(sourceField);
      const displayName = fieldInfo?.display_name;
      return displayName ? `${cleanedField}(${displayName})` : cleanedField;
    }
    // 找不到时也返回清理后的字段名
    return cleanedField;
  };

  const handleOpenTool = () => {
    const configuredUids = formData.value.tools.map(item => item.tool.uid).filter(uid => !!uid);
    const uids = configuredUids.length
      ? configuredUids
      : formData.value.selectTool.filter(uid => !!uid);
    if (!uids.length) return;
    const [activeUid, ...restUids] = uids;
    const query: Record<string, string> = {};
    ['scene_id', 'scope_id', 'scope_type'].forEach((key) => {
      const value = route.query[key];
      if (typeof value === 'string' && value) {
        query[key] = value;
      }
    });
    if (restUids.length) {
      query.open_tools = restUids.join(',');
    }
    const { href } = router.resolve({
      name: 'toolDetail',
      params: { uid: activeUid },
      query,
    });
    window.open(href, '_blank');
  };

  const handleTypeChange = (toolIndex: number, configIndex: number) => {
    formData.value.tools[toolIndex].config[configIndex].target_value = '';
    if (formData.value.tools[toolIndex].config[configIndex].target_field_type) {
      formData.value.tools[toolIndex].config[configIndex].target_field_type = '';
    }
  };

  // 递归查找树形数据中的字段
  const findFieldInTree = (fields: LocalOutputFields[], rawName: string): LocalOutputFields | undefined => {
    for (const field of fields) {
      if (field.raw_name === rawName) {
        return field;
      }
      if (field.children && field.children.length > 0) {
        const found = findFieldInTree(field.children, rawName);
        if (found) {
          return found;
        }
      }
    }
    return undefined;
  };

  // 获取 tree 的选中值（返回节点对象）
  const getTreeSelectedValue = (toolIndex: number, configIndex: number): LocalOutputFields | undefined => {
    const configItem = formData.value.tools[toolIndex]?.config[configIndex];
    if (configItem?.target_value_type === 'field' && configItem.target_value) {
      // 根据 target_value 查找对应的节点对象
      const field = findFieldByValue(localOutputFields.value, configItem.target_value);
      if (field) {
        // 返回节点对象，用于 tree 的 selected 属性
        return field;
      }
    }
    return undefined;
  };

  const handleTargetValueChange = (data: LocalOutputFields, toolIndex: number, configIndex: number) => {
    // 父级节点不可选
    if (data.children && data.children.length > 0) {
      return;
    }
    const localOutputField = findFieldInTree(localOutputFields.value, data.raw_name);

    // 如果 data.json_path 存在，则使用 data.json_path，否则使用 data.raw_name
    formData.value.tools[toolIndex].config[configIndex].target_value = data.json_path || data.raw_name;

    // 使用 Map 直接获取对应的 select ref
    const key = `${toolIndex}_${configIndex}`;
    const selectRef = targetValueSelectMap.get(key);

    // 设置select显示的值
    if (selectRef) {
      selectRef.selected = [{
        raw_name: data.json_path || data.raw_name,
        label: getOutputFieldDisplayName(data),
      }];
      selectRef.hidePopover();
    }

    // 结果字段来源（策略配置中添加）
    if (localOutputField?.target_field_type) {
      formData.value.tools[toolIndex].config[configIndex].target_field_type = localOutputField.target_field_type;
    }
  };

  const handleTargetValueClear = (toolIndex: number, configIndex: number) => {
    formData.value.tools[toolIndex].config[configIndex].target_value = '';
    formData.value.tools[toolIndex].config[configIndex].target_field_type = '';
  };

  // 递归查找字段（支持 json_path 和 raw_name）
  const findFieldByValue = (fields: LocalOutputFields[], targetValue: string): LocalOutputFields | undefined => {
    for (const field of fields) {
      // 匹配 json_path 或 raw_name
      if (
        field.json_path === targetValue
        || field.raw_name === targetValue
        || field.display_name === targetValue
        || (!!field.raw_name && targetValue.endsWith(`(${field.raw_name})`))
        || (!!field.display_name && field.raw_name && `${field.display_name}(${field.raw_name})` === targetValue)
      ) {
        return field;
      }
      if (field.children && field.children.length > 0) {
        const found = findFieldByValue(field.children, targetValue);
        if (found) {
          return found;
        }
      }
    }
    return undefined;
  };

  // 设置已存在配置的 select 选中状态
  const setSelectValues = () => {
    for (let t = 0; t < formData.value.tools.length; t += 1) {
      const toolConfig = formData.value.tools[t];
      for (let c = 0; c < toolConfig.config.length; c += 1) {
        const configItem = toolConfig.config[c];
        // 只处理类型为 'field' 且有 target_value 的配置项
        if (configItem.target_value_type === 'field' && configItem.target_value) {
          // 查找对应的字段（支持 json_path 和 raw_name）
          const field = findFieldByValue(localOutputFields.value, configItem.target_value);
          // 使用 Map 直接获取对应的 select ref
          const key = `${t}_${c}`;
          const selectRef = targetValueSelectMap.get(key);

          if (field && selectRef) {
            // 设置 select 的选中值
            selectRef.selected = [{
              raw_name: field.json_path || field.raw_name,
              label: getOutputFieldDisplayName(field),
            }];
          }
        }
      }
    }
  };

  const handleFormItemChange = (val: any, toolIndex: number, configIndex: number) => {
    // 检查值是否真的变化了，避免循环触发
    const currentValue = formData.value.tools[toolIndex]?.config[configIndex]?.target_value;
    if (_.isEqual(currentValue, val)) {
      return;
    }
    if (val) {
      formRef.value.clearValidate(`tools.${toolIndex}.config.${configIndex}.target_value`);
    }
    formData.value.tools[toolIndex].config[configIndex].target_value = val;
  };

  // 删除工具配置
  const handleDeleteTool = (element: ToolConfig) => {
    const deleteTool = element.tool.uid;
    formData.value.tools = formData.value.tools.filter(tool => tool.tool.uid !== deleteTool);
    formData.value.selectTool = formData.value.tools.map(tool => tool.tool.uid);
    const next = new Map(toolsDetailData.value);
    next.delete(deleteTool);
    next.delete(String(deleteTool));
    toolsDetailData.value = next;
    syncSelectedToolTags();
  };

  const handleSubmit = () => {
    const tastQueue = [formRef.value.validate()];

    Promise.all(tastQueue).then(() => {
      emit('submit', _.cloneDeep(formData.value.tools));
      closeDialog();
    });
  };

  const closeDialog = () => {
    resetFormData();
    showEditSql.value = false;
  };

  // 快捷关闭
  const handleUpdateIsShow = () => {
    resetFormData();
  };

  const setFormData = async (data: FormData['tools']) => {
    formData.value.tools = _.cloneDeep(data);

    if (formData.value.tools.length > 0) {
      formData.value.selectTool = formData.value.tools.map(tool => tool.tool.uid);

      // 使用 Promise.all 并发获取所有工具详情
      const toolDetailPromises = formData.value.tools
        .filter(toolConfig => toolConfig.tool.uid)
        .map(async (toolConfig, index) => {
          const toolDetail = await fetchToolsDetail(toolConfig.tool.uid);
          // 对每个工具详情执行对比逻辑，返回更新后的配置
          const updatedToolConfig = processToolDetailComparison(toolConfig, toolDetail);
          return { index, updatedToolConfig, toolDetail };
        });

      try {
        const results = await Promise.all(toolDetailPromises);
        // 更新 formData 中的工具配置
        results.forEach(({ index, updatedToolConfig }) => {
          formData.value.tools[index] = updatedToolConfig;
        });
        // 设置已存在配置的 select 选中状态
        nextTick(() => {
          setSelectValues();
          syncSelectedToolTags();
        });
      } catch (error) {
        console.error('获取工具详情时发生错误:', error);
      }
    }
  };

  // 构建工具级联列表的通用函数
  const buildToolCascaderList = (data: ToolDetailModel[], searchKeyword = '') => {
    let filteredData = [...data];

    // 如果有搜索关键词，进一步过滤（匹配工具名称或工具类型）
    if (searchKeyword) {
      const keyword = searchKeyword.toLowerCase();
      filteredData = filteredData.filter((tool) => {
        const toolName = tool.name.toLowerCase();
        const toolTypeText = toolTypeMap.value[tool.tool_type as keyof typeof toolTypeMap.value]?.toLowerCase() || '';
        return toolName.includes(keyword) || toolTypeText.includes(keyword);
      });
    }

    if (props.flatToolList) {
      toolCascaderList.value = [{
        id: '',
        name: '',
        children: filteredData.map(({ uid, version, name, tool_type }) => ({ id: uid, version, name, tool_type })),
      }];
      return;
    }

    // 构建级联列表
    toolCascaderList.value = props.tagData
      .map(item => ({
        id: item.tag_id,
        name: item.tag_name,
        children: item.tag_id === '-2'
          ? filteredData
            .filter(tool => !tool.tags || tool.tags.length === 0)
            .map(({ uid, version, name, tool_type }) => ({ id: uid, version, name, tool_type }))
          : filteredData
            .filter(tool => tool.tags && tool.tags.includes(item.tag_id))
            .map(({ uid, version, name, tool_type }) => ({ id: uid, version, name, tool_type })),
      }))
      .filter(item => item.children.length > 0);
  };

  // 远程搜索方法
  const handleRemoteMethod = async (searchValue: string): Promise<void> => {
    if (!props.allToolsData) return;
    buildToolCascaderList(props.allToolsData, searchValue);
  };

  // 递归转换树形数据；策略字段按类型分组，展示对齐 main0909
  const transformOutputFields = (fields: Array<Record<string, any>>): LocalOutputFields[] => {
    if (!Array.isArray(fields)) {
      return [];
    }
    const toNode = (item: Record<string, any>, asGroupedLeaf = false): LocalOutputFields => {
      const hasChildren = Array.isArray(item.children) && item.children.length > 0;
      let children: LocalOutputFields[] | undefined;
      if (hasChildren) {
        children = transformOutputFields(item.children);
      } else if (asGroupedLeaf) {
        children = [];
      }
      return {
        ...item,
        raw_name: item.raw_name,
        display_name: item.display_name,
        description: item.description,
        children,
      };
    };

    const shouldGroup = fields.some(item => item.target_field_type && !item.children?.length);
    if (!shouldGroup) {
      return fields.map(item => toNode(item));
    }

    const groupLabelMap: Record<string, string> = {
      basic: t('基本信息'),
      data: t('事件内容'),
      evidence: t('事件证据'),
    };
    const grouped = new Map<string, LocalOutputFields[]>();
    fields.forEach((item) => {
      const type = String(item.target_field_type || 'basic');
      if (!grouped.has(type)) {
        grouped.set(type, []);
      }
      grouped.get(type)?.push(toNode(item, true));
    });

    return [...grouped.entries()].map(([type, children]) => ({
      raw_name: groupLabelMap[type] || type,
      display_name: '',
      children,
    }));
  };

  // 获取输出字段显示名称
  const getOutputFieldDisplayName = (field: LocalOutputFields): string => (
    field.display_name
      ? `${field.raw_name}(${field.display_name})`
      : field.raw_name
  );

  const getSelectedFieldDisplayName = (toolIndex: number, configIndex: number): string => {
    const field = getTreeSelectedValue(toolIndex, configIndex);
    return field ? getOutputFieldDisplayName(field) : '';
  };

  watch(() => props.outputFields, (val: Array<Record<string, any>>) => {
    localOutputFields.value = transformOutputFields(val || []);
  }, {
    immediate: true,
    deep: true,
  });

  const syncToolCascaderList = () => {
    if (!props.flatToolList && !props.tagData?.length) {
      return;
    }
    isToolLoading.value = false;
    buildToolCascaderList(props.allToolsData || []);
  };

  watch(
    () => [props.allToolsData, props.tagData] as const,
    () => {
      syncToolCascaderList();
    },
    { immediate: true, deep: true },
  );

  watch(showEditSql, (isShow) => {
    if (!isShow) {
      return;
    }
    syncToolCascaderList();
    const isToolSourceEmpty = props.flatToolList ? !props.allToolsData?.length : !props.tagData?.length;
    if (isToolSourceEmpty) {
      refreshToolList();
    }
  });

  defineExpose<Expose>({
    setFormData: async (data: FormData['tools']) => {
      await setFormData(data);
    },
    setActiveFieldName: (fieldName: string) => {
      activeFieldName.value = fieldName;
    },
  });
</script>
<style scoped lang="postcss">
:global(.field-reference-sideslider .tool-select-row) {
  display: flex;
  align-items: flex-end;
}

:global(.field-reference-sideslider .tool-open-link.bk-button) {
  height: 32px;
  margin-bottom: var(--bk-theme-space-16);
  margin-left: var(--bk-theme-space-16);
  font-size: var(--bk-theme-font-size-sm);
}

:global(.field-reference-sideslider .tool-open-link-icon) {
  margin-left: var(--bk-theme-space-4);
  font-size: var(--bk-theme-font-size-sm);
  color: inherit;
}

:global(.field-reference-sideslider form.field-reference-form > div > .bk-form-item) {
  margin-bottom: var(--bk-theme-space-16);
}

:global(.field-reference-sideslider .bk-sideslider-footer) {
  padding-left: var(--bk-theme-space-40);
  margin-top: var(--bk-theme-space-8);
}

:global(.field-reference-sideslider .filed-wrapper > .bk-form-item) {
  margin-bottom: 0;
}

:global(.field-reference-sideslider .filed-wrapper .bk-form-item:has(+ .field-list)) {
  margin-bottom: var(--bk-theme-space-24);
}

:global(.field-reference-sideslider .filed-wrapper:has(.collapse-panel > div[style*="display: none"]) .field-title) {
  margin-bottom: 0;
}

.field-reference-sideslider {
  .custom-title {
    align-items: center;

    .line {
      width: 1px;
      height: 12px;
      margin: auto var(--bk-theme-space-12);background-color: var(--bk-theme-border-strong);
    }
  }

  .field-reference-form {padding: var(--bk-theme-space-16) var(--bk-theme-space-32);

    :deep(.bk-form-error-tips) {
      z-index: 2;
    }

    .filed-wrapper {
      position: relative;
      padding: var(--bk-theme-space-12) var(--bk-theme-space-24);
      margin-bottom: var(--bk-theme-space-16);
      background-color: var(--bk-theme-surface-subtle);
      border-radius: var(--bk-theme-card-radius);

      :deep(.collapse-panel) {
        border: none;
        background: transparent;
      }

      .field-list {
        display: flex;
        padding-right: 0;
        padding-left: 0;
        margin-bottom: var(--bk-theme-space-12);
        background: var(--bk-theme-surface-subtle);
        flex-direction: column;

        > .field-item:last-child {
          margin-bottom: 0;
        }
      }


      .field-drag-icon {
        margin-right: var(--bk-theme-space-8);
        font-size: var(--bk-theme-font-size-lg);
        color: var(--bk-theme-text-weak);
        cursor: move;
      }

      .field-title :deep(.audit-icon-angle-fill-down),
      .field-title :deep(.audit-icon-angle-fill-rignt) {
        font-size: var(--bk-theme-font-size-sm);
        color: var(--bk-theme-text-weak);
      }

      .field-title-icon {
        position: absolute;
        top: 0;
        right: 0;
        display: flex;
        align-items: center;
        padding: var(--bk-theme-space-4) var(--bk-theme-space-2);
        background: transparent;
        border: none;

        .field-title-icon-item {
          font-size: 13px;
          color: var(--bk-theme-border-strong);
          cursor: pointer;
          background: transparent;
          border: none;
          outline: none;
          box-shadow: none;

          &:hover {
            color: #3858ff;
          }
        }
      }

      .field-title,
      .field-item,
      .field-column-labels {
        display: flex;
        align-items: center;
        margin: var(--bk-theme-space-4) 0;

        .field-reference-type {
          width: 120px;
          margin: 0 var(--bk-theme-space-12);

          :deep(.bk-select) {
            width: 100%;
          }
        }

        .field-key,
        .field-value {
          flex: 1 1 220px;
          min-width: 0;
        }

        .field-display {
          display: flex;
          align-items: center;
          height: 30px;
          min-width: 0;
          padding: 0 var(--bk-theme-space-8);
          overflow: hidden;
          font-size: 12px;
          line-height: 18px;
          color: #63656e;
          white-space: nowrap;
          background-color: var(--bk-theme-surface-subtle);
          border: 1px solid var(--bk-theme-border-default);
          border-radius: var(--bk-theme-control-radius);
        }

        .field-value-suffix {
          flex: none;
          margin-left: 10px;
          font-size: var(--bk-theme-font-size-sm);
          line-height: 20px;
          color: #979ba5;
          white-space: nowrap;

          &.is-placeholder {
            visibility: hidden;
          }
        }

        &.field-title {
          margin-top: 0;
        }

        &.field-column-labels {
          margin-bottom: 0;
          font-size: var(--bk-theme-font-size-sm);
          font-weight: 400;
          line-height: 20px;
          color: var(--bk-theme-text-default);
        }

        &.field-column-labels + .field-item {
          margin-top: var(--bk-theme-form-label-gap);
        }

        .field-value {
          color: var(--bk-theme-text-default);

          /* border: 1px solid var(--bk-theme-border-strong); */

          &:hover {
            border-color: var(--bk-theme-text-weak);
          }
        }

        &.field-column-labels .field-value {
          color: var(--bk-theme-text-default);
        }

        .field-list-empty {
          padding: var(--bk-theme-space-24) 0;
          font-size: 12px;
          color: var(--bk-theme-text-weak);
          text-align: center;
        }
      }
    }
  }
}

.field-target-select {
  :deep(.bk-select-empty),
  :deep(.bk-select-content .bk-exception) {
    display: none;
  }

  :deep(.bk-select-trigger .bk-input--text),
  :deep(.bk-select-trigger input) {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :deep(.bk-select-trigger input::placeholder) {
    color: var(--bk-theme-text-disabled);
    opacity: 1;
  }

  :deep(.bk-node-row),
  :deep(.bk-node-content),
  :deep(.bk-node-text) {
    min-width: 0;
    overflow: hidden;
  }

  :deep(.field-target-node-text) {
    width: 100%;
    min-width: 0;
  }
}

.create-tool-group {
  padding: 0 var(--bk-theme-space-12);
  text-align: center;
  flex: 1;
}

.refresh {
  padding: 0 var(--bk-theme-space-12);
  color: var(--bk-theme-color-brand-2);
  text-align: center;
  cursor: pointer;
  border-left: 1px solid var(--bk-theme-border-default);
  flex: 1;
}
</style>
