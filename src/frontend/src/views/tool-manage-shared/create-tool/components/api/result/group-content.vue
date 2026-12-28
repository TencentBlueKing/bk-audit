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
  <vuedraggable
    class="draggable-box"
    :group="{
      name: 'field',
      pull: false,
      push: true
    }"
    item-key="key"
    :list="localValue"
    @change="handelValueDragChange">
    <template #item="{ element }">
      <div
        class="draggable-element"
        :data-group-key="element.key">
        <div
          class="draggable-heard"
          @click="handelOpenUp(element)">
          <audit-icon
            class="move"
            type="move"
            @click.stop />
          <span v-if="!element.isInput">
            <audit-icon
              class="angle-fill-down"
              :style="element.isOpen ? '' : 'transform: rotate(270deg);' "
              type="angle-fill-down" />
            <span class="heard-title"> {{ element.name }}</span>
            <audit-icon
              class="edit-fill"
              type="edit-fill"
              @click.stop="handleEdit(element.key)" />
          </span>
          <span
            v-else
            class="group-name-editor"
            @click.stop>
            <bk-input
              :model-value="element.name"
              @blur="handleBlur(element.key)"
              @change="(value: any) => handlechange(value, element.key)" />
          </span>
          <bk-popover
            ref="popoverDeleteRef"
            :disabled="localValue.length === 1"
            placement="bottom"
            theme="light"
            trigger="click"
            width="300">
            <audit-icon
              class="delete"
              :style="localValue.length === 1 ? 'color: #979ba5;cursor: not-allowed;' : ''"
              type="delete"
              @click.stop />
            <template #content>
              <div class="popover-delete-title">
                {{ t('确认删除该分组？') }}
              </div>
              <div class="popover-delete-text">
                {{ t('删除分组后，分组内的字段与相关设置也会同步删除，请谨慎操作！') }}
              </div>
              <div class="popover-delete-button-group">
                <bk-button
                 
                  theme="danger"
                  @click.stop="handleDelete(element.key)" style="margin-right: var(--bk-theme-space-8)">
                  {{ t('删除') }}
                </bk-button>
                <bk-button
                  @click.stop="handleDeleteCancel">
                  {{ t('取消') }}
                </bk-button>
              </div>
            </template>
          </bk-popover>
        </div>
        <content
          v-if="element.isOpen"
          :ref="(el: any) => setContentRef(el, element.key)"
          :group-key="element.key"
          :group-output-fields="element.output_fields"
          :is-edit-mode="isEditMode"
          :is-grouping="isGrouping"
          :result-data="resultData"
          @group-content-change="handleGroupContentChange" />
      </div>
    </template>
  </vuedraggable>
</template>
<script setup lang='ts'>
  import { nextTick, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import Vuedraggable from 'vuedraggable';

  import resultDataModel from '@model/tool/api';

  import content from './content.vue';

  interface Props {
    resultData: Array<resultDataModel> | string,
    isEditMode: boolean,
    isGrouping: boolean,
  }
  interface Exposes {
    addGroup:() => void,
    openGroup:(val: boolean) => void,
    handleGetResultConfig: () => void;
    setConfigs:(data: any) => void;
    deleteNotExistedFields: () => void;
  }

  defineProps<Props>();
  const contentRefs = ref<Map<string, any>>(new Map());
  const { t } = useI18n();
  const popoverDeleteRef = ref();
  const localValue = ref([
    {
      name: '分组',
      isInput: false,
      isOpen: true,
      key: Date.now().toString(),
      config: null,
      output_fields: [],
    },
  ]);

  // 设置 content 组件引用
  const setContentRef = (el: any, key: string) => {
    if (el) {
      contentRefs.value.set(key, el);
    } else {
      contentRefs.value.delete(key);
    }
  };
  // 拖拽
  const handelValueDragChange = (dragEvent: any) => {
    console.log('dragEvent', dragEvent);
  };
  const handlechange = (value: string, key: string) => {
    localValue.value = localValue.value.map((item: any) => {
      if (item.key === key) {
        // eslint-disable-next-line no-param-reassign
        item.name = value;
      }
      return item;
    });
  };
  const handleEdit = (val: string) => {
    localValue.value = localValue.value.map((item: any) => {
      if (item.key === val) {
        // eslint-disable-next-line no-param-reassign
        item.isInput = true;
      }
      return item;
    });
  };
  const handleBlur = (val: string) => {
    localValue.value = localValue.value.map((item: any) => {
      if (item.key === val) {
        // eslint-disable-next-line no-param-reassign
        item.isInput = false;
      }
      return item;
    });
  };

  // 打开收起
  const handelOpenUp = (element: any) => {
    localValue.value = localValue.value.map((item: any) => {
      if (item.key === element.key) {
        // eslint-disable-next-line no-param-reassign
        item.isOpen = !item.isOpen;
      }
      return item;
    });
  };

  // 删除
  const handleDelete = (val: string) => {
    if (localValue.value.length > 1) {
      localValue.value = localValue.value.filter((item: any) => item.key !== val);
    }
  };
  const handleDeleteCancel = () => {
    popoverDeleteRef.value?.hide();
  };
  // 监听分组内容改变
  const handleGroupContentChange = (val: any, key: string | number) => {
    localValue.value = localValue.value.map((item: any) => {
      if (item.key === key) {
        // eslint-disable-next-line no-param-reassign
        item.config = val;
      }
      return item;
    });
  };
  defineExpose<Exposes>({
    // 添加组 key 当前时间戳
    addGroup() {
      // 生成不重复的分组名称
      const generateUniqueGroupName = () => {
        const existingNames = localValue.value.map(item => item.name);
        let maxNumber = 0;
        // 查找现有分组名称中的最大数字
        existingNames.forEach((name: string) => {
          const match = name.match(/^分组(\d+)$/);
          if (match) {
            const num = parseInt(match[1], 10);
            if (num > maxNumber) {
              maxNumber = num;
            }
          }
        });
        // 如果没有任何数字分组，从1开始
        if (maxNumber === 0) {
          maxNumber = existingNames.filter(name => name === '分组').length;
        }
        return `分组${maxNumber + 1}`;
      };
      const newGroupKey = Date.now().toString();
      localValue.value.push({
        name: generateUniqueGroupName(),
        isInput: false,
        isOpen: true,
        key: newGroupKey,
        config: null,
        output_fields: [],
      });
      return newGroupKey;
    },
    openGroup(val: boolean) {
      localValue.value = localValue.value.map((item: any) => {
        // eslint-disable-next-line no-param-reassign
        item.isOpen = !val;
        return item;
      });
    },
    // 提交获取内容
    handleGetResultConfig() {
      return localValue.value;
    },
    setConfigs(data: any) {
      localValue.value = data.map((item: any, index: number) => ({
        name: item.name,
        isInput: false,
        isOpen: true,
        key: Date.now().toString() + index,
        config: null,
        output_fields: item.output_fields,
      }));
    },
    deleteNotExistedFields() {
      nextTick(() => {
        // 遍历所有分组，调用每个分组的 content 组件的 deleteNotExistedFields 方法
        contentRefs.value.forEach((contentRef) => {
          if (contentRef && typeof contentRef.deleteNotExistedFields === 'function') {
            contentRef.deleteNotExistedFields();
          }
        });
      });
    },
  });
</script>

<style lang="postcss" scoped>
.draggable-box {
  .draggable-element {
    position: relative;
    padding-top: var(--bk-theme-space-16);
    cursor: pointer;

    .draggable-heard {
      display: flex;
      height: 32px;
      padding: 0 var(--bk-theme-space-16) 0 var(--bk-theme-space-8);
      vertical-align: middle;
      cursor: pointer;
      background: var(--bk-theme-surface-soft);
      border-radius: var(--bk-theme-control-radius);
      align-items: center;

      .move {
        color: var(--bk-theme-border-strong);
        cursor: move;
      }

      > span {
        display: inline-flex;
        gap: var(--bk-theme-space-8);
        align-items: center;
        margin-left: var(--bk-theme-space-8);
      }

      .angle-fill-down {
        display: inline-block;
        font-size: 12px;
        line-height: 12px;
        color: var(--bk-theme-text-weak);
      }

      .heard-title {
        font-size: 12px;
        font-weight: 700;
        line-height: 20px;
        letter-spacing: 0;
        color: var(--bk-theme-text-strong);
      }

      .group-name-editor {
        height: 28px;

        :deep(.bk-input) {
          height: 28px;
        }

        :deep(.bk-input--text) {
          height: 26px;
          line-height: 26px;
        }
      }

      .edit-fill {
        font-size: 16px;
        color: var(--bk-theme-border-strong);
        cursor: pointer;

        &:hover {
          color: var(--bk-theme-color-brand-2);
        }
      }

      .delete {
        position: absolute;
        right: var(--bk-theme-space-16);
        font-size: 16px;
        color: var(--bk-theme-color-danger-2);
        cursor: pointer;
      }
    }
  }
}

.popover-delete-title {
  font-size: 16px;
  line-height: 20px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);
}

.popover-delete-text {
  margin-top: var(--bk-theme-space-4);
  font-size: 12px;
  line-height: 20px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);
}

.popover-delete-button-group {
  display: flex;
  margin-top: var(--bk-theme-space-4);
  justify-content: flex-end;
  align-items: center;
}
</style>
