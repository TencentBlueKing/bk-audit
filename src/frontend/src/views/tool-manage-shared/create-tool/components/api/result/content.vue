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
  <div class="result-content">
    <div class="content-item">
      <div class="content-lable">
        {{ t('选择展示字段') }}
      </div>
      <bk-select
        ref="selectRef"
        v-model="selectValue"
        :auto-height="false"
        collapse-tags
        custom-content
        display-key="name"
        filterable
        id-key="json_path"
        multiple
        multiple-mode="tag"
        :popover-options="{
          placement: 'top',
        }"
        @search-change="handleTreeSearchChange"
        @tag-remove="handelTagRemove">
        <bk-tree
          ref="treeRef"
          :check-strictly="false"
          children="children"
          class="result-field-tree"
          :data="treeData"
          expand-all
          label="name"
          :show-node-type-icon="false">
          <template #default="{ data }">
            <span class="field-tree-node">
              <bk-checkbox
                v-if="!data.children || data.children.length === 0"
                v-model="data.isChecked"
                @change="(val: any) => handleCheckboxChange(val, data)" />
              <span class="field-tree-label">{{ `${data.name}(${data.json_path})` }}</span>
            </span>
          </template>
        </bk-tree>
      </bk-select>
    </div>
    <div
      v-if="selectValue.length > 0"
      class="content-item">
      <div class="content-lable">
        {{ t('设置展示字段') }}
      </div>
      <vuedraggable
        :group="{
          name: 'field',
          pull: false,
          push: true
        }"
        item-key="json_path"
        :list="selectedItems">
        <template #item="{ element }">
          <component
            :is="modelComMap(element)"
            ref="comRef"
            :data="element"
            :is-edit-mode="isEditMode"
            :is-grouping="isGrouping"
            :list-data="selectedItems"
            :output-fields="outputFields"
            :tree-data="treeData"
            @close="handleClose"
            @config-change="(...args: unknown[]) => handleConfigChange(args[0] as any, args[1] as string)"
            @list-config-change="(...args: unknown[]) =>
              handleListConfigChange(args[0] as any, args[1] as string, args[2] as any)" />
        </template>
      </vuedraggable>
    </div>
  </div>
</template>
<script setup lang='ts'>
  import { nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import Vuedraggable from 'vuedraggable';

  import resultDataModel from '@model/tool/api';

  import { buildTree } from './build-tree';
  import listModel from './list-table.vue';
  import objectModel from './object-table.vue';

  interface Props {
    resultData: Array<resultDataModel> | string | Record<string, any>,
    groupKey?: string,
    isEditMode: boolean,
    groupOutputFields?: any,
    isGrouping: boolean
  }

  interface Exposes {
    handleGetResultConfig: () => void;
    handleGetGroupResultConfig: () => void;
    setConfigs: (data: any) => void;
    deleteNotExistedFields: () => void;
  }
  interface Emits {
    (e: 'groupContentChange', data: any, id: string | number): void
  }
  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();

  const { t } = useI18n();
  const modelComMap = (item: Record<string, any>) => (item?.type === 'table' ?  listModel : objectModel);
  const selectValue = ref<string[]>([]);
  const selectedId = ref<string[]>([]);
  const selectedItems = ref<any[]>([]);
  const treeData = ref<any[]>([]);
  const outputFields = ref<any[]>([]);
  const initTreeDatas = ref<any[]>([]);

  const noGroupfields = ref<any[]>([]); // 无分组记录选择的字段

  // 递归查找节点并勾选（公共函数）
  const findAndCheckNode = (nodes: any[], targetJsonPath: string): boolean => {
    for (const node of nodes) {
      if (node.json_path === targetJsonPath) {
        handleCheckboxChange(true, node);
        return true;
      }
      if (node.children?.length > 0 && findAndCheckNode(node.children, targetJsonPath)) {
        return true;
      }
    }
    return false;
  };

  // 批量恢复选中状态
  const restoreCheckedNodes = (outputFieldsData: any[]) => {
    outputFieldsData?.forEach((item: any) => {
      findAndCheckNode(treeData.value, item.json_path);
    });
  };

  // 搜索
  const handleTreeSearchChange = (val: any) => {
    if (!val) {
      treeData.value = initTreeDatas.value;
      return;
    }

    // 递归搜索树形结构
    const searchTree = (nodes: any[]) => nodes.filter((node: any) => {
      // 检查当前节点是否匹配
      const currentMatch = node.name.includes(val);

      // 递归搜索子节点
      let childrenMatch = false;
      if (node.children && node.children.length > 0) {
        const filteredChildren = searchTree(node.children);
        if (filteredChildren.length > 0) {
          childrenMatch = true;
          // 保留匹配的子节点
          // eslint-disable-next-line no-param-reassign
          node.children = filteredChildren;
        }
      }

      // 如果当前节点匹配或有匹配的子节点，则保留该节点
      return currentMatch || childrenMatch;
    });

    treeData.value = searchTree(JSON.parse(JSON.stringify(initTreeDatas.value)));
  };
  // 删除已选 tag 时，同步更新选中数组，触发 watch 反向更新树勾选状态
  const handelTagRemove = (val: string) => {
    if (!val) return;

    // tag 文本格式为 `${name}(${json_path})`，从中解析出 json_path
    const match = val.match(/\((.*)\)$/);
    const jsonPath = match?.[1];
    if (!jsonPath) return;

    const index = selectedId.value.indexOf(jsonPath);
    if (index > -1) {
      selectedId.value.splice(index, 1);
      selectValue.value.splice(index, 1);
      selectedItems.value.splice(index, 1);
    }
  };

  const handleCheckboxChange = (val: any, node: any) => {
    if (val) {
      // 选中时添加name到selectValue
      if (!selectedId.value.includes(node.json_path)) {
        selectedId.value.push(node.json_path);
        selectValue.value.push(`${node.name}(${node.json_path})`);
        selectedItems.value.push(node);
      }
    } else {
      // 取消选中时从selectValue中删除name
      const index = selectedId.value.indexOf(node.json_path);
      if (index > -1) {
        selectedId.value.splice(index, 1);
        selectValue.value.splice(index, 1);
        selectedItems.value.splice(index, 1);
      }
    }
  };

  // 关闭
  const handleClose = (item: any) => {
    // 删除对应的item treeData中的isChecked 改为false
    const index = selectedId.value.indexOf(item.json_path);
    if (index > -1) {
      selectedId.value.splice(index, 1);
      selectValue.value.splice(index, 1);
      selectedItems.value.splice(index, 1);
    }
  };
  // kv组件配置更新
  const handleConfigChange = (data: any, jsonPath: string) => {
    if (data) {
      // 更新对应的item treeData中的isChecked 改为false
      const node = selectedItems.value.find(item => item.json_path === jsonPath);
      if (node) {
        node.config = data;
      }
    }
  };
  // list组件配置更新
  const handleListConfigChange = (data: any, jsonPath: string, listInfo: any) => {
    if (data) {
      // 更新对应的item treeData中的isChecked 改为false
      const node = selectedItems.value.find(item => item.json_path === jsonPath);
      if (node) {
        node.list = JSON.parse(JSON.stringify(data));
        node.listDescription = listInfo.desc;
        node.listName = listInfo.name;
      }
    }
  };

  watch(
    () => selectedId.value, (newVal) => {
      // 递归更新树中所有节点的isChecked状态
      const updateTreeCheckedState = (nodes: any[], selectedIds: string[]) => nodes.map((node: any) => {
        // 更新当前节点的选中状态
        // eslint-disable-next-line no-param-reassign
        node.isChecked = selectedIds?.includes(node.json_path);

        // 递归更新子节点
        if (node.children && node.children.length > 0) {
          // eslint-disable-next-line no-param-reassign
          node.children = updateTreeCheckedState(node.children, selectedIds);
        }

        // 递归更新list中的子节点
        if (node.list && node.list.length > 0) {
          // eslint-disable-next-line no-param-reassign
          node.list = updateTreeCheckedState(node.list, selectedIds);
        }

        return node;
      }, {
        deep: true,
      });

      treeData.value = updateTreeCheckedState(JSON.parse(JSON.stringify(treeData.value)), newVal);
    },
    {
      immediate: true,
      deep: true,
    },
  );
  watch(
    () => selectedItems.value, (newVal) => {
      emits('groupContentChange', newVal, props?.groupKey || '');
    },
    {
      immediate: true,
      deep: true,
    },
  );

  const normalizeResultData = (value: any) => {
    const raw = typeof value === 'string' ? JSON.parse(value) : value;
    return Array.isArray(raw) ? raw : buildTree(raw);
  };

  watch(() => props.resultData, (newVal: any) => {
    if (newVal) {
      initTreeDatas.value = normalizeResultData(newVal);
      treeData.value = initTreeDatas.value;

      // 分组模式：恢复选中状态
      if (props.groupOutputFields?.length > 0) {
        restoreCheckedNodes(props.groupOutputFields);
        outputFields.value = props.groupOutputFields;
      }
    }
  }, {
    deep: true,
    immediate: true,
  });

  defineExpose<Exposes>({
    // 提交获取内容
    handleGetResultConfig() {
      return selectedItems.value;
    },
    handleGetGroupResultConfig() {
      return  {
        groupKey: props.groupKey,
        items: selectedItems.value,
      };
    },
    // 非分组模式：恢复配置
    setConfigs(data: any) {
      nextTick(() => {
        const fields = data[0].output_fields || [];
        noGroupfields.value = fields;
        restoreCheckedNodes(fields);
        outputFields.value = fields;
      });
    },
    deleteNotExistedFields() {
      nextTick(() => {
        // 遍历出 treeData.value 树形结构的所有json_path
        const getAllJsonPaths = (nodes: any[]): string[] => {
          let paths: string[] = [];

          nodes.forEach((node: any) => {
            // 添加当前节点的json_path
            if (node.json_path) {
              paths.push(node.json_path);
            }

            // 递归遍历children
            if (node.children && node.children.length > 0) {
              paths = paths.concat(getAllJsonPaths(node.children));
            }

            // 递归遍历list
            if (node.list && node.list.length > 0) {
              paths = paths.concat(getAllJsonPaths(node.list));
            }
          });

          return paths;
        };

        const allJsonPaths = getAllJsonPaths(treeData.value);

        // 将当前已选节点转为 output_fields 结构，便于在交互配置后重新调试时做 diff
        const selectedItemsToFields = (items: any[]) => items.map((item: any) => {
          if (item.type === 'table') {
            return {
              raw_name: item.name,
              json_path: item.json_path,
              description: item.listDescription || '',
              display_name: item.listName || '',
              drill_config: null,
              enum_mappings: null,
              field_config: {
                field_type: 'table',
                output_fields: (item.list || []).map((listItem: any) => ({
                  raw_name: listItem.name,
                  json_path: listItem.json_path,
                  description: listItem?.description || listItem?.config?.description || '',
                  display_name: listItem?.display_name || listItem?.config?.display_name || '',
                  drill_config: listItem?.drill_config || listItem?.config?.drill_config || null,
                  enum_mappings: {
                    mappings: listItem?.enum_mappings?.mappings || listItem?.config?.mappings || [],
                  },
                })),
              },
            };
          }
          return {
            raw_name: item.name,
            json_path: item.json_path,
            description: item?.config?.description || '',
            display_name: item?.config?.display_name || '',
            drill_config: item?.config?.drill_config || null,
            enum_mappings: {
              mappings: item?.config?.mappings || [],
            },
            field_config: {
              field_type: 'kv',
            },
          };
        });

        // 通用的过滤函数
        const filterFields = (fields: any[]): any[] => fields.map((field: any) => {
          // 深拷贝字段，避免直接修改原对象
          const filteredField = JSON.parse(JSON.stringify(field));

          // 如果有field_config.output_fields，检查其中的json_path是否存在
          if (filteredField.field_config?.output_fields && Array.isArray(filteredField.field_config.output_fields)) {
            // 过滤output_fields，只保留存在的json_path
            const nestedFields = filteredField.field_config.output_fields;
            // eslint-disable-next-line max-len
            filteredField.field_config.output_fields = nestedFields.filter((outputField: any) => allJsonPaths.includes(outputField.json_path));
          }

          return filteredField;
        }).filter((field: any) => {
          // 检查主json_path是否存在
          const mainPathExists = allJsonPaths.includes(field.json_path);

          // 如果有field_config.output_fields，检查过滤后是否还有项
          if (field.field_config?.output_fields && Array.isArray(field.field_config.output_fields)) {
            // 如果主路径存在，或者output_fields过滤后不为空，则保留该项
            return mainPathExists || field.field_config.output_fields.length > 0;
          }

          // 如果没有output_fields，只检查主路径是否存在
          return mainPathExists;
        });

        // 判断是分组模式还是非分组模式
        if (props.isGrouping && props.groupOutputFields) {
          // 分组模式：优先用 groupOutputFields，否则从当前已选同步
          const sourceFields = props.groupOutputFields.length > 0
            ? props.groupOutputFields
            : selectedItemsToFields(selectedItems.value);
          const filteredFields = filterFields(sourceFields);
          // 先清理所有选中状态
          selectedId.value = [];
          selectValue.value = [];
          selectedItems.value = [];
          // 然后恢复勾选状态
          restoreCheckedNodes(filteredFields);
          outputFields.value = filteredFields;
          // 通过事件更新分组数据
          emits('groupContentChange', filteredFields, props.groupKey || '');
        } else {
          // 非分组模式：优先用 noGroupfields，交互配置后回退到当前已选
          const sourceFields = noGroupfields.value.length > 0
            ? noGroupfields.value
            : selectedItemsToFields(selectedItems.value);
          const filteredFields = filterFields(sourceFields);
          // 先清理所有选中状态
          selectedId.value = [];
          selectValue.value = [];
          selectedItems.value = [];
          // 然后恢复勾选状态
          restoreCheckedNodes(filteredFields);
          noGroupfields.value = filteredFields;
          outputFields.value = filteredFields;
        }
      });
    },
  });
</script>

<style lang="postcss" scoped>

.content-item {
  display: flex;
  flex-direction: column;
  gap: var(--bk-theme-space-6);
  margin-top: var(--bk-theme-space-16);

  .content-lable {
    font-size: 12px;
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  & + & {
    gap: var(--bk-theme-space-8);
  }
}

.underline-dashed {
  text-decoration: underline;
  text-decoration-style: dashed;
  text-decoration-color: var(--bk-theme-border-strong);
  text-underline-offset: 2px;
}

</style>
<style lang="postcss">
.api-tree-ref {
  .bk-node-row.is-selected {
    background-color: var(--bk-theme-surface-default) !important;
  }
}

.result-field-tree .bk-node-text {
  display: flex;
  align-items: center;
  line-height: var(--bk-theme-line-height-sm);
}

.result-field-tree .field-tree-node {
  display: inline-flex;
  align-items: center;
  gap: var(--bk-theme-space-8);
  min-height: 20px;
  line-height: var(--bk-theme-line-height-sm);
}

.result-field-tree .field-tree-label {
  line-height: var(--bk-theme-line-height-sm);
}

.result-field-tree .bk-checkbox {
  display: inline-flex;
  flex: none;
  align-items: center;
  height: 16px;
  line-height: 16px;
}

.result-field-tree .bk-checkbox-input {
  display: inline-block;
  margin: 0;
  vertical-align: middle;
}
</style>
