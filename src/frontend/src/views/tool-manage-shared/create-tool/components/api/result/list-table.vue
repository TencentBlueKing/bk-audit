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
  <div class="list-table bk-theme-form--inline">
    <div class="list-table-head">
      <audit-icon
        class="move"
        type="move" />
      <span class="head-text">{{ `${data.name}(${data.json_path})` }}</span>
      <bk-tag
        class="type-tag"
        theme="warning">
        {{ t('表格') }}
      </bk-tag>
      <audit-icon
        class="close"
        type="close"
        @click="handleClose" />
    </div>
    <div class="list-table-body">
      <div class="list-info">
        <bk-input
          v-model="listInfo.name"
         
          style="width: 400px; margin-bottom: var(--bk-theme-space-8)"
          @change="handleListInfoChange">
          <template #prefix>
            <span class="info-prefix">{{ t('表格显示名') }} </span>
          </template>
        </bk-input>
        <bk-input
          v-model="listInfo.desc"
         
          style="width: 100%;margin-left: 20px; margin-bottom: var(--bk-theme-space-8)"
          @change="handleListInfoChange">
          <template #prefix>
            <span class="info-prefix">{{ t('表格说明') }} </span>
          </template>
        </bk-input>
      </div>
      <div class="list-content">
        <div class="content-title">
          {{ t('表格字段设置') }}
        </div>
        <div class="content">
          <div class="render-field">
            <div class="field-header-row">
              <div
                class="field-value"
                style="flex: 0 0 200px;border-left: none;">
                {{ t('字段名') }}
              </div>
              <div
                class="field-value"
                style="flex: 0 0 250px;">
                {{ t('显示名') }}
              </div>
              <div
                class="field-value"
                style="flex: 0 0 250px;">
                {{ t('字段值映射') }}
              </div>
              <div
                class="field-value"
                style="flex: 0 0 300px;">
                {{ t('字段下钻') }}
              </div>
              <div
                class="field-value">
                <span
                  v-bk-tooltips="{ content: t(`在${resultWord}结果页，鼠标移入label，即可显示字段说明`) }"
                  class="underline-dashed">{{ t('字段说明') }}</span>
              </div>
              <div
                class="field-value"
                :style="`flex: 0 0 ${addList.length > 0 ? 80 : 50}px;`" />
            </div>
          </div>
          <vuedraggable
            class="draggable-box"
            :group="{
              name: 'field',
              pull: false,
              push: true
            }"
            item-key="key"
            :list="list">
            <template #item="{ element, index }">
              <div>
                <div class="render-field">
                  <div class="field-row">
                    <div
                      class="field-value"
                      style="flex: 0 0 200px;border-left: none;">
                      <audit-icon
                        class="field-value-move"
                        type="move" />
                      <span class="field-value-text">
                        <tooltips :data="element.name" />
                      </span>
                    </div>
                    <div
                      class="field-value"
                      style="flex: 0 0 250px;">
                      <bk-form-item
                        error-display-type="tooltips"
                        label=""
                        label-width="0">
                        <bk-input v-model="element.display_name" />
                      </bk-form-item>
                    </div>
                    <div
                      class="field-value"
                      style="flex: 0 0 250px;background-color: #fff;">
                      <bk-form-item
                        error-display-type="tooltips"
                        label=""
                        label-width="0">
                        <div class="field-value-div">
                          <span
                            :class="element?.enum_mappings?.mappings.length === 0 ? `field-span` : `field-span-black`"
                            @click="handleAddEnumMapping(element)">
                            {{ t(element?.enum_mappings?.mappings.length === 0 ? '请点击配置' : '已配置') }}
                          </span>
                          <audit-popconfirm
                            v-if="element?.enum_mappings?.mappings.length"
                            :ref="(el: any) => mappingsPopconfirmRefs[index] = el"
                            :confirm-handler="() => handleRemoveMappings(index)"
                            :content="t('删除操作无法撤回，请谨慎操作！')"
                            :title="t('确认删除该配置？')"
                            @hide="() => handleMappingsPopconfirmHide(index)">
                            <audit-icon
                              class="remove-mappings-btn remove-btn"
                              :class="{ 'is-popconfirm-visible': mappingsPopconfirmVisible[index] }"
                              type="delete-fill"
                              @click="() => handleMappingsPopconfirmShow(index)" />
                          </audit-popconfirm>
                        </div>
                      </bk-form-item>
                    </div>
                    <div
                      class="field-value"
                      style="flex: 0 0 300px;background-color: #fff;">
                      <bk-form-item
                        error-display-type="tooltips"
                        label=""
                        label-width="0">
                        <div
                          class="field-value-div"
                          @mouseleave="() => handleDrillMouseLeave(index)">
                          <template v-if="element.drill_config && element.drill_config.length > 0">
                            <bk-popover
                              placement="top"
                              theme="black">
                              <span
                                @click="() => handleClick(element.json_path, element.drill_config)">
                                {{ t('已配置') }}
                                <span style="color: #3a84ff;">{{ element.drill_config?.length }}</span>
                                {{ t('个工具') }}
                              </span>
                              <template #content>
                                <div>
                                  <div
                                    v-for="config in element.drill_config"
                                    :key="config.tool.uid">
                                    {{ getToolNameAndType(config.tool.uid).name }}
                                  </div>
                                </div>
                              </template>
                            </bk-popover>
                            <!-- 删除 -->
                            <audit-popconfirm
                              :ref="(el: any) => drillPopconfirmRefs[index] = el"
                             
                              :confirm-handler="() => handleRemove(index)"
                              :content="t('移除操作无法撤回，请谨慎操作！')"
                              :title="t('确认移除以下工具？')"
                              @hide="() => handleDrillPopconfirmHide(index)" style="margin-left: var(--bk-theme-space-8)">
                              <audit-icon
                                class="remove-btn"
                                :class="{ 'is-popconfirm-visible': drillPopconfirmVisible[index] }"
                                type="delete-fill"
                                @click="() => handleDrillPopconfirmShow(index)" />
                              <template #content>
                                <bk-table
                                  ref="refTable"
                                  :columns="columns"
                                  :data="element.drill_config"
                                  height="auto"
                                  max-height="100%"
                                  show-overflow-tooltip
                                  stripe />
                              </template>
                            </audit-popconfirm>
                            <bk-popover
                              v-if="element.drill_config
                                .some((drill:any) => !(drill.tool.version >= (toolMaxVersionMap[drill.tool.uid] || 1)))"
                              placement="top"
                              theme="black">
                              <audit-icon
                                class="renew-tips"
                                type="info-fill" />
                              <template #content>
                                <div>
                                  <div>{{ t('以下工具已更新，请确认：') }}</div>
                                  <div
                                    v-for="drill in element.drill_config
                                      // eslint-disable-next-line max-len
                                      .filter((drill: any) => !(drill.tool.version >= (toolMaxVersionMap[drill.tool.uid] || 1)))"
                                    :key="drill.tool.uid">
                                    {{ getToolNameAndType(drill.tool.uid).name }}
                                  </div>
                                </div>
                              </template>
                            </bk-popover>
                          </template>
                          <span
                            v-else
                            style="color: #c4c6cc;"
                            @click="() => handleClick(element.json_path)">
                            {{ t('请点击配置') }}
                          </span>
                        </div>
                      </bk-form-item>
                    </div>
                    <div
                      class="field-value">
                      <bk-form-item
                        error-display-type="tooltips"
                        label=""
                        label-width="0">
                        <bk-input v-model="element.description" />
                      </bk-form-item>
                    </div>
                    <div
                      class="field-value operation-cell"
                      :style="`flex: 0 0 ${addList.length > 0 ? 80 : 50}px;border-right: none !important;`">
                      <bk-form-item
                        error-display-type="tooltips"
                        label=""
                        label-width="0">
                        <bk-popover
                          v-if="addList.length > 0"
                          :ref="(el: any) => addPopoverRefs[index] = el"
                          ext-cls="field-required-pop"
                          placement="bottom"
                          theme="light"
                          trigger="click">
                          <audit-icon
                            class="add-fill field-icon"
                            type="add-fill" />
                          <template #content>
                            <div class="field-required-pop-hideen">
                              <div
                                v-for="(addItem, addIndex) in addList"
                                :key="addIndex"
                                class="field-required-item"
                                @click="handleInsertAfter(index, addItem)">
                                {{ addItem.name }}
                              </div>
                            </div>
                          </template>
                        </bk-popover>
                        <audit-icon
                          class="reduce-fill field-icon"
                          type="reduce-fill"
                          @click="handleDelect(element.json_path)" />
                      </bk-form-item>
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </vuedraggable>
          <div
            v-if="addList.length > 0"
            class="add-field">
            <bk-popover
              ref="requiredListRef"
              ext-cls="field-required-pop"
              placement="top"
              theme="light"
              trigger="click">
              <span>
                <audit-icon
                  class="plus-circle"
                  type="plus-circle" />
                <span class="plus-circle-text"> {{ t('添加字段') }}</span>
              </span>
              <template #content>
                <div class="field-required-pop-hideen">
                  <div
                    v-for="(item, index) in addList"
                    :key="index"
                    class="field-required-item"
                    @click="handleAddList(item)">
                    {{ item.name }}
                  </div>
                </div>
              </template>
            </bk-popover>
          </div>
        </div>
      </div>
    </div>
    <!-- 字段映射 -->
    <field-dict
      ref="fieldDictRef"
      v-model:showFieldDict="showFieldDict"
      :edit-data="enumMappingsData"
      @submit="handleDictSubmit" />

    <!-- 字段下钻 -->
    <field-reference
      ref="fieldReferenceRef"
      v-model:showFieldReference="showFieldReference"
      :all-tools-data="allToolsData"
      :output-fields="fieldsData"
      :tag-data="toolTagData"
      @open-tool="handleOpenTool"
      @refresh-tool-list="handleRefreshToolList"
      @submit="handleFieldSubmit" />
    <!-- 循环所有工具 -->
    <div
      v-for="item in allOpenToolsData"
      :key="item">
      <component
        :is="DialogVue"
        :ref="(el:any) => dialogRefs[item] = el"
        :all-tools-data="allToolsData"
        :tags-enums="toolTagData"
        @open-field-down="openFieldDown" />
    </div>
  </div>
</template>
<script setup lang='tsx'>
  import type { Column } from 'bkui-vue/lib/table/props';
  import { computed, type ComputedRef, inject, nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import Vuedraggable from 'vuedraggable';

  import resultDataModel from '@model/tool/api';

  import Tooltips from '@components/show-tooltips-text/index.vue';

  import DialogVue from '@views/tools/tools-square/components/dialog/dialog.vue';
  import { useToolManageContext } from '@views/tool-manage-shared/context';

  import FieldReference from '../../data-search/components/field-reference/index.vue';

  import useRequest from '@/hooks/use-request';
  import { useToolDialog } from '@/hooks/use-tool-dialog';
  import fieldDict from '@/views/strategy-manage/strategy-create/components/step2/components/event-table/field-dict.vue';

  interface Props {
    data: any,
    outputFields: any,
    treeData: Array<resultDataModel>,
    // isGrouping: boolean
  }
  interface Emits {
    (e: 'close', id: string): void
    (e: 'listConfigChange', data: any, path: string, listInfo: any): void
  }
  interface FieldItem {
    raw_name: string;
    display_name: string;
    description: string;
    json_path: string;
    children: FieldItem[];
  }

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();
  const { t } = useI18n();
  const resultWord = inject<ComputedRef<string>>('apiResultWord', computed(() => '查询'));
  const toolManageCtx = useToolManageContext();
  const fieldReferenceRef = ref();
  const listInfo = ref({
    name: '',
    desc: '',
  });
  const list = ref<any[]>([]);
  const addList = ref<any[]>([]);
  const addPopoverRefs = ref<Record<number, any>>({});
  const showFieldDict = ref(false);
  const showFieldReference = ref(false);

  const mappingsPopconfirmRefs = ref<Record<number, any>>({});
  const mappingsPopconfirmVisible = ref<Record<number, boolean>>({});
  const drillPopconfirmRefs = ref<Record<number, any>>({});
  const drillPopconfirmVisible = ref<Record<number, boolean>>({});
  const toolMaxVersionMap = ref<Record<string, number>>({});

  const enumMappingsData = ref<any[]>([]);
  // 点击字段映射记录id
  const enumMappingsId = ref('');
  // 点击字段下钻记录id
  const fieldDictId = ref('');

  // 转换树形数据
  const transformTreeData = (nodes: any[]): FieldItem[] => {
    if (!Array.isArray(nodes)) {
      return [];
    }
    return nodes.map((node: any) => ({
      raw_name: node.name || '',
      display_name: node.display_name || '',
      description: node.description || '',
      json_path: node.json_path || '',
      children: [],
    }));
  };

  // 使用 computed 创建 fieldsData
  const fieldsData = computed<FieldItem[]>(() => {
    // 只使用当前table字段
    if (!props.data || !props.data.list) {
      return [];
    }
    return transformTreeData(props.data.list);
  });

  // 关闭
  const handleClose = () => {
    emits('close', props.data);
  };

  // 点击字段映射
  const handleAddEnumMapping = (element: any) => {
    enumMappingsId.value = element.json_path;
    enumMappingsData.value = element.enum_mappings?.mappings || [];
    showFieldDict.value = true;
  };

  // 字段映射提交
  const handleDictSubmit = (data: any) => {
    list.value = list.value.map((item: any) => {
      if (item.json_path === enumMappingsId.value) {
        // eslint-disable-next-line no-param-reassign
        item.enum_mappings.mappings = data;
      }
      return item;
    });
  };

  const columns = [{
    label: () => t('工具列表'),
    render: ({ data }: {data: any}) => <div>{getToolNameAndType(data.tool.uid).name}</div>,
  }] as Column[];

  const getToolNameAndType = (uid: string) => {
    const tool = allToolsData.value.find((item: any) => item.uid === uid);
    return tool ? {
      name: tool.name,
      type: tool.tool_type,
    } : {
      name: '',
      type: '',
    };
  };

  const handleClick = (id: string, drillConfig?: any) => {
    fieldDictId.value = id;
    showFieldReference.value = true;
    // 编辑
    if (drillConfig) {
      fieldReferenceRef.value.setFormData(drillConfig);
    }
  };
  // 删除值
  const  handleRemove = async (index: number) => {
    list.value[index].drill_config = [];
  };
  // 字段下钻气泡框显示/隐藏处理
  const handleDrillPopconfirmShow = (index: number) => {
    drillPopconfirmVisible.value[index] = true;
  };

  const handleDrillPopconfirmHide = (index: number) => {
    drillPopconfirmVisible.value[index] = false;
  };

  const handleDrillMouseLeave = (index: number) => {
    // 如果气泡框未显示，则关闭气泡框
    if (drillPopconfirmRefs.value[index] && !drillPopconfirmVisible.value[index]) {
      drillPopconfirmRefs.value[index].hide();
    }
  };

  const handleRemoveMappings = async (index: number) => {
    list.value[index].enum_mappings = {
      collection_id: '',
      mappings: [],
    };
  };

  const handleMappingsPopconfirmHide = (index: number) => {
    mappingsPopconfirmVisible.value[index] = false;
  };

  // 字段值映射气泡框显示/隐藏处理
  const handleMappingsPopconfirmShow = (index: number) => {
    mappingsPopconfirmVisible.value[index] = true;
  };

  // 使用工具对话框hooks
  const {
    allOpenToolsData,
    dialogRefs,
    openFieldDown,
    handleOpenTool,
  } = useToolDialog();
  // 获取可用于下钻的工具列表（平台/场景由 context 注入）
  const {
    data: allToolsData,
    run: fetchAllTools,
  } = useRequest(toolManageCtx.fetchTools as any, {
    defaultValue: [] as any[],
    defaultParams: toolManageCtx.getToolsDefaultParams(),
    onSuccess: (data: any[]) => {
      toolMaxVersionMap.value = data.reduce((res: Record<string, number>, item: any) => {
        res[item.uid] = item.version;
        return res;
      }, {} as Record<string, number>);
    },
  });
  // 获取标签列表
  const {
    data: toolTagData,
  } = useRequest(toolManageCtx.fetchTags as any, {
    defaultValue: [] as any[],
    manual: true,
    onSuccess: () => {
      if (toolManageCtx.refreshToolsAfterTags) {
        fetchAllTools(toolManageCtx.getToolsDefaultParams());
      }
    },
  });

  const handleRefreshToolList = () => {
    fetchAllTools(toolManageCtx.getToolsDefaultParams());
  };
  // 提交字段下钻
  const handleFieldSubmit = (data: any) => {
    showFieldReference.value = false;
    list.value = list.value.map((item: any) => {
      if (item.json_path === fieldDictId.value) {
        // eslint-disable-next-line no-param-reassign
        item.drill_config = data || [];
      }
      return item;
    });
  };

  // 移除
  const handleDelect = (path: string) => {
    // list 移除项目
    list.value = list.value.filter((item: any) => item.json_path !== path);
  };
  // 添加
  const handleAddList = (item: any) => {
    // 将项目添加到list.value
    list.value = [...list.value, item];
    // 从addList.value中移除项目
    addList.value = addList.value.filter((addItem: any) => addItem.json_path !== item.json_path);
  };

  // 在指定行下方插入字段
  const handleInsertAfter = (index: number, item: any) => {
    // 关闭 popover
    if (addPopoverRefs.value[index]) {
      addPopoverRefs.value[index].hide();
    }
    // 从 addList 中移除已插入的项目
    addList.value = addList.value.filter((addItem: any) => addItem.json_path !== item.json_path);
    // 在当前行下方插入
    list.value.splice(index + 1, 0, item);
  };

  // 在树形结构中查找节点的函数
  const findNode = (treeData: any[], targetJsonPath: string): any => {
    if (!treeData || !Array.isArray(treeData)) return null;
    for (const node of treeData) {
      if (node.json_path === targetJsonPath) {
        return node;
      }

      if (node.children && node.children.length > 0) {
        const foundInChildren = findNode(node.children, targetJsonPath);
        if (foundInChildren) {
          return foundInChildren;
        }
      }

      if (node.list && node.list.length > 0) {
        const foundInList = findNode(node.list, targetJsonPath);
        if (foundInList) {
          return foundInList;
        }
      }
    }
    return null;
  };

  const handleListInfoChange = () => {
    emits('listConfigChange', list.value, props.data.json_path, listInfo.value);
  };
  watch(() => list.value, (val) => {
    addList.value = [];
    emits('listConfigChange', val, props.data.json_path, listInfo.value);
    const node = findNode(props.treeData, props.data.json_path);
    // 过滤出node.list中不在当前val中的项目，并保持数据结构一致
    const valJsonPaths = val.map((item: any) => item.json_path);
    addList.value = node.list.filter((item: any) => !valJsonPaths.includes(item.json_path))
      .map((item: any) => {
        // 查找val中对应的项目，如果有则使用val中的完整结构，否则使用基础结构
        const existingItem = val.find((valItem: any) => valItem.json_path === item.json_path);
        return existingItem ? { ...existingItem } : {
          ...item,
          display_name: '',
          description: '',
          drill_config: [],
          enum_mappings: {
            mappings: [],
          },
        };
      });
  }, {
    deep: true,
  });

  watch(() => props.outputFields, (val: any) => {
    if (val && val.length > 0) {
      nextTick(() => {
        // 查找匹配的元素
        const matchedEl = val.find((el: any) => el.json_path === props.data.json_path);
        if (matchedEl) {
          listInfo.value.name = matchedEl.display_name || '';
          listInfo.value.desc = matchedEl.description || '';
          list.value = (matchedEl.field_config?.output_fields || []).map((outItem: any) => {
            const foundNode = props.data?.list?.find((e: any) => e.json_path === outItem.json_path) || {};
            return {
              ...foundNode,
              display_name: outItem.display_name || '',
              description: outItem.description || '',
              drill_config: outItem.drill_config || [],
              enum_mappings: {
                mappings: outItem.enum_mappings?.mappings || [],
              },
            };
          });
        } else {
          // 没有找到匹配项时，使用默认值
          list.value = props.data.list.map((item: any) => ({
            ...item,
            display_name: '',
            enum_mappings: {
              mappings: [],
            },
            drill_config: [],
            description: '',
          }));
        }
      });
    } else {
      list.value = props.data.list.map((item: any) => ({
        ...item,
        display_name: '',
        enum_mappings: {
          mappings: [],
        },
        drill_config: [],
        description: '',
      }));
    }
  }, {
    immediate: true,
    deep: true,
  });
</script>
<style lang="postcss" scoped>
.list-table {
  position: relative;
  margin-top: var(--bk-theme-space-8);
  border: 1px solid var(--bk-theme-border-default);
  border-radius: 2px 2px var(--bk-theme-radius-8) var(--bk-theme-radius-8);

  .list-table-head {
    display: flex;
    height: 32px;
    padding: 0 var(--bk-theme-space-16) 0 var(--bk-theme-space-8);
    background: var(--bk-theme-surface-subtle);
    border-bottom: 1px solid var(--bk-theme-border-default);
    border-radius: 2px 2px 0 0;
    align-items: center;

    .move {
      margin-left: var(--bk-theme-space-4);
      color: var(--bk-theme-border-strong);
      cursor: move;
    }

    .head-text {
      margin-left: var(--bk-theme-space-8);
      font-size: 12px;
      font-weight: 700;
      line-height: var(--bk-theme-line-height-sm);
      letter-spacing: 0;
      color: var(--bk-theme-text-strong);
    }

    .type-tag {
      margin-left: var(--bk-theme-space-8);
    }

    .close {
      position: absolute;
      right: var(--bk-theme-space-16);
      color: var(--bk-theme-text-weak);
      cursor: pointer;
    }
  }

  .list-info {
    display: flex;
    padding: var(--bk-theme-space-16) var(--bk-theme-space-12) 0;
  }

  .info-prefix {
    display: inline-block;
    height: 31px;
    padding-right: var(--bk-theme-space-4);
    padding-left: var(--bk-theme-space-4);
    line-height: 31px;
    text-align: center;
    background: var(--bk-theme-table-header-bg);
    border-right: .5px solid var(--bk-theme-border-strong);border-radius: var(--bk-theme-control-radius) 0 0 var(--bk-theme-control-radius);
  }

  .list-content {
    padding: var(--bk-theme-space-12);

    .content-title {
      font-size: 12px;
      letter-spacing: 0;
      color: var(--bk-theme-text-default);
    }

    .content {
      padding-top: var(--bk-theme-space-12);
    }
  }
}

.render-field {
  display: flex;
  min-width: 640px;
  overflow: hidden;

  /* border: 1px solid var(--bk-theme-border-default); */
  border-radius: 0 0 var(--bk-theme-radius-8) var(--bk-theme-radius-8);

  &:has(> .field-header-row) {
    border-radius: 0;
  }
  user-select: none;
  flex-direction: column;
  flex: 1;

  .field-select {
    width: 40px;
    text-align: center;
    background: var(--bk-theme-table-header-bg);
  }

  .field-operation {
    width: 170px;
    padding-left: var(--bk-theme-space-16);
    background: var(--bk-theme-table-header-bg);
    border-left: 1px solid var(--bk-theme-border-default);
  }


}

:deep(.field-value) {
  display: flex;
  flex: 1;

  /* width: 180px; */
  overflow: hidden;
  border-left: 1px solid var(--bk-theme-border-default);
  align-items: center;

  .field-value-div {
    display: flex;
    padding: 0 var(--bk-theme-space-8);
    cursor: pointer;
    align-items: center;

    &:hover {
      .remove-btn {
        display: block;
      }
    }

    .remove-btn {
      position: absolute;
      top: 36%;
      right: 28px;
      z-index: 1;
      display: none;
      font-size: 12px;
      color: var(--bk-theme-border-strong);
      transition: all .15s;

      &.is-popconfirm-visible {
        display: block;
      }
    }

    .remove-mappings-btn {
      top: 40%;
      right: 8px;
    }

    .renew-tips {
      position: absolute;
      right: 8px;
      font-size: 14px;
      color: var(--bk-theme-color-brand-2);
    }
  }

  .bk-form-item.is-error {
    .bk-input--text {background-color: var(--bk-theme-fill-danger);
    }
  }

  .bk-form-item {
    width: 100%;

    .bk-input .bk-input--text,
    .bk-select-trigger {
      padding-left: var(--bk-theme-space-16);
    }

    .bk-input,
    .bk-date-picker-editor,
    .bk-select-trigger,
    .bk-select-tag,
    .date-picker {
      box-sizing: border-box;
      height: 42px !important;
      background: transparent;
      border: 1px solid transparent;
      border-radius: 0;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-input:hover:not(.is-focused),
    .bk-select:hover:not(.is-focus) .bk-select-trigger,
    .bk-date-picker-editor:hover {
      border: 1px solid var(--bk-theme-border-hover) !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .icon-wrapper {
      top: 6px;
    }

    .bk-input.is-focused:not(.is-readonly),
    .bk-select.is-focus .bk-select-trigger {
      border: 1px solid var(--bk-theme-color-brand-2) !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-select .bk-input,
    .bk-select .bk-input:hover,
    .bk-select .bk-input.is-focused,
    .bk-select-tag {
      background: transparent !important;
      border: 0 !important;
      border-radius: 0 !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-form-error-tips {
      top: 12px
    }
  }
}

.field-header-row {
  display: flex;
  height: 42px;
  font-size: 12px;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-strong);
  background: var(--bk-theme-surface-muted);
  align-items: center;

  .field-value {
    padding-left: var(--bk-theme-space-16);
  }

  .field-value.is-required {
    &::after {
      margin-left: var(--bk-theme-space-4);
      color: red;
      content: '*';
    }
  }

  .field-select,
  .field-operation {
    background: var(--bk-theme-surface-muted);
  }
}

.field-row {
  display: flex;
  overflow: hidden;
  font-size: 12px;
  line-height: 42px;
  color: var(--bk-theme-text-default);
  border-right: 1px solid var(--bk-theme-border-default);
  border-bottom: 1px solid var(--bk-theme-border-default);
  transition: background-color .2s;

  &:hover {
    color: var(--bk-theme-text-strong);background: var(--bk-theme-fill-selected);
  }
}

/* 行 hover 时，整行所有单元格一起高亮 */
:deep(.field-row:hover .field-value) {background: var(--bk-theme-fill-selected) !important;
}

/* 行 hover 时，输入类组件也跟随高亮，边框仍走控件自己的悬停和聚焦 */
:deep(.field-row:hover .bk-form-item .bk-input),
:deep(.field-row:hover .bk-form-item .bk-date-picker-editor),
:deep(.field-row:hover .bk-form-item .bk-select-trigger),
:deep(.field-row:hover .bk-form-item .bk-select-tag),
:deep(.field-row:hover .bk-form-item .date-picker) {
  color: var(--bk-theme-text-strong) !important;
  background: var(--bk-theme-fill-selected) !important;
  transition: none !important;
}

:deep(.field-row:hover .bk-form-item .bk-input .bk-input--text),
:deep(.field-row:hover .bk-form-item .bk-input input),
:deep(.field-row:hover .bk-form-item .bk-input .bk-input--text input),
:deep(.field-row:hover .bk-form-item .bk-input-wrapper),
:deep(.field-row:hover .bk-form-item .bk-input-wrapper .bk-input--text) {
  color: var(--bk-theme-text-strong) !important;
  background: var(--bk-theme-fill-selected) !important;
  transition: none !important;
}

/* placeholder 颜色稍微变浅一点 */
:deep(.field-row:hover .bk-form-item .bk-input .bk-input--text::placeholder),
:deep(.field-row:hover .bk-form-item .bk-input input::placeholder) {
  /* 使用略深的灰色，让“请输入”在浅蓝背景上仍然可见 */
  color: var(--bk-theme-border-strong) !important;
}

.field-icon {
  margin-left: var(--bk-theme-space-16);
  font-size: 14px;
  color: var(--bk-theme-border-strong);
  cursor: pointer;
}

.add-fill {
  &:hover {
    /* 新增 icon hover 加深一个色号 */
    color: var(--bk-theme-text-weak);
  }
}

.reduce-fill {
  &:hover {
    /* 删除 icon hover 变红色 */
    color: var(--bk-theme-color-danger-2);
  }
}


.add-field {
  margin-top: var(--bk-theme-space-12);
}

.plus-circle {
  font-size: 14px;
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.plus-circle-text {
  font-size: 12px;
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.field-span {
  margin-left: var(--bk-theme-space-4);
  color: var(--bk-theme-border-strong);
  cursor: pointer;
}

.underline-dashed {
  text-decoration: underline;
  text-decoration-style: dashed;
  text-decoration-color: var(--bk-theme-border-strong);
  text-underline-offset: 5px;
  cursor: pointer;
}

.field-value-move {
  margin-left: var(--bk-theme-space-4);
  font-size: 18px;
  color: var(--bk-theme-border-strong);
  cursor: move;
}

.field-value-text {
  margin-left: var(--bk-theme-space-4);
  color: var(--bk-theme-text-default);
}

.field-span-black {
  margin-left: var(--bk-theme-space-4);
  color: var(--bk-theme-text-default);
  cursor: pointer;
}

.field-required-pop-hideen {
  max-height: 300px;
  overflow-y: auto;
}

.list-table-body {
  background-color: var(--bk-theme-table-header-bg);
}
</style>
