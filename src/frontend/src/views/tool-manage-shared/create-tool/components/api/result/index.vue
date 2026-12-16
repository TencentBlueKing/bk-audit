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
  <card-part-vue :title="t(`${resultWord}结果设置`)">
    <template #content>
      <div class="group-box">
        <span
          v-bk-tooltips="{ content: t(`开启后，${resultWord}结果将按字段分组展示`) }"
          class="underline-dashed">
          {{ t('是否分组') }}
        </span>
        <bk-switcher
          v-model="outputConfigEnableGrouping.enable_grouping"
          :before-change="handleEnableGrouping"
          class="group"
          theme="primary" />
        <span v-if="outputConfigEnableGrouping.enable_grouping">
          <span
            class="group-button"
            @click="handleAddGroup">
            <audit-icon
              class="plus-circle"
              type="plus-circle" />
            <span class="plus-circle-tex">{{ t('添加分组') }}</span>
          </span>
          <span class="line" />
          <span>
            <span
              class="plus-circle-tex"
              @click="handleOpenGroup">{{ t(openGroup ? '一键展开分组' : '一键收起分组') }}</span>
          </span>
        </span>
      </div>
      <content
        v-if="!isGrouping"
        ref="contentRef"
        :is-edit-mode="isEditMode"
        :is-grouping="outputConfigEnableGrouping.enable_grouping"
        :result-data="resultData" />
      <group-content
        v-else
        ref="groupContentRef"
        :is-edit-mode="isEditMode"
        :is-grouping="outputConfigEnableGrouping.enable_grouping"
        :result-data="resultData" />
    </template>
  </card-part-vue>
</template>
<script setup lang="ts">
  import { computed, nextTick, provide, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import resultDataModel from '@model/tool/api';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';

  import CardPartVue from '../../card-part.vue';

  import content from './content.vue';
  import groupContent from './group-content.vue';


  interface Props {
    isEditMode: boolean,
    resultData: Array<resultDataModel> | string,
    usageScene?: string,
  }
  interface Exposes {
    handleGetResultConfig: () => void;
    setConfigs: (data: any) => void;
    deleteNotExistedFields: () => void;
  }

  const props = defineProps<Props>();
  const resultWord = computed(() => (props.usageScene === 'data_analysis' ? '分析' : '查询'));
  provide('apiResultWord', resultWord);
  const contentRef = ref();
  const { t } = useI18n();
  const groupContentRef = ref();
  const openGroup = ref(false);
  const outputConfigEnableGrouping = ref({
    enable_grouping: false,
  });
  const isGrouping  = ref(false);
  const handleEnableGrouping = (lastValue: boolean) => new Promise<boolean>((resolve, reject) => {
    if (lastValue) {
      isGrouping.value = true;
      // 开启分组
      const contentRefData  = contentRef.value?.handleGetResultConfig(); // 分组前的配置信息
      resolve(true);
      nextTick(() => {
        const setConfigsData = [
          {
            name: '分组1',
            output_fields: contentRefData,
          },
        ];
        groupContentRef.value?.setConfigs(setConfigsData);
      });
    } else {
      const groupContentRefData =  groupContentRef.value?.handleGetResultConfig(); // 分组后的配置信息

      if (groupContentRefData.length > 1) {
        openAuditConfirm({
          kind: 'danger',
          title: t('当前存在多个分组，请先合并至一个分组后再关闭'),
          cancelText: t('取消'),
          confirmText: t('确定'),
          onConfirm() {
            outputConfigEnableGrouping.value.enable_grouping = true;
            isGrouping.value = true;
            reject(true);
          },
          onCancel() {
            outputConfigEnableGrouping.value.enable_grouping = true;
            isGrouping.value = true;
            reject(true);
          },
        });
        return;
      }
      resolve(false);
      isGrouping.value = false;
      outputConfigEnableGrouping.value.enable_grouping = false;
      nextTick(() => {
        contentRef.value?.setConfigs(groupContentRefData);
      });
    }
  });
  // 添加分组
  const handleAddGroup = async () => {
    const newGroupKey = groupContentRef.value?.addGroup();
    // 等待DOM更新后滚动到新分组位置
    nextTick(() => {
      // 增加延迟确保DOM完全渲染
      setTimeout(() => {
        if (newGroupKey) {
          const newGroupElement = document.querySelector(`[data-group-key="${newGroupKey}"]`);
          if (newGroupElement) {
            newGroupElement.scrollIntoView({
              behavior: 'smooth',
              block: 'start',
            });
          }
        }
      }, 100);
    });
  };
  // 一键展开分组
  const handleOpenGroup = () => {
    openGroup.value = !openGroup.value;
    groupContentRef.value?.openGroup(openGroup.value);
  };
  // 获取配置信息
  const getResultConfig = () => {
    if (outputConfigEnableGrouping.value.enable_grouping) {
      const groupContentRefData =  groupContentRef.value?.handleGetResultConfig();
      const isGroupOutputConfig = {
        enable_grouping: true,
        groups: [] as Array<{ name: string; output_fields: any[] }>,
      };
      isGroupOutputConfig.groups = groupContentRefData.map((item: any) => {
        const groupConfig = {
          name: item.name, // 分组名
          output_fields: item.config?.map((configItem: any) => {
            // 表格
            if (configItem.type === 'table') {
              return {
                raw_name: configItem.name,
                json_path: configItem.json_path,
                description: configItem.listDescription || '',
                display_name: configItem.listName || '',
                drill_config: null,
                enum_mappings: null,
                field_config: {
                  field_type: 'table',
                  output_fields: configItem?.list?.map((listItem: any) => ({
                    raw_name: listItem.name,
                    json_path: listItem.json_path,
                    description: listItem?.description || '',
                    display_name: listItem?.display_name || '',
                    drill_config: listItem?.drill_config || null,
                    enum_mappings: {
                      mappings: listItem?.enum_mappings?.mappings || [],
                    },
                  })),
                },
              };
            }
            // 对象
            return {
              raw_name: configItem.name,
              json_path: configItem.json_path,
              description: configItem.config?.description || '',
              display_name: configItem.config?.display_name || '',
              drill_config: configItem.config?.drill_config || null,
              field_config: {
                field_type: 'kv',
              },
              enum_mappings: {
                mappings: configItem.config?.mappings || [],
              },
            };
          }),
        };
        return groupConfig;
      });
      return isGroupOutputConfig;
    }
    const contentRefData  = contentRef.value?.handleGetResultConfig();

    const noGroupOutputConfig = {
      enable_grouping: false,
      groups: [] as Array<{ name: string; output_fields: any[] }>,
    };

    noGroupOutputConfig.groups[0] = {
      name: '',
      output_fields: contentRefData.map((item: any) => {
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
              output_fields: item.list.map((listItem: any) => ({
                raw_name: listItem.name,
                json_path: listItem.json_path,
                description: listItem?.description || '',
                display_name: listItem?.display_name || '',
                drill_config: listItem?.drill_config || null,
                enum_mappings: {
                  mappings: listItem?.enum_mappings?.mappings || [],
                },
              })),
            },
          };
        }
        return {
          raw_name: item.name,
          json_path: item.json_path,
          description: item?.config.description || '',
          display_name: item?.config.display_name || '',
          drill_config: item?.config.drill_config || null,
          enum_mappings: {
            mappings: item?.config.mappings || [],
          },
          field_config: {
            field_type: 'kv',
          },
        };
      }),
    };
    return noGroupOutputConfig;
  };
  defineExpose<Exposes>({
    // 提交获取字段
    handleGetResultConfig() {
      return getResultConfig();
    },
    setConfigs(data: any) {
      outputConfigEnableGrouping.value.enable_grouping = data.enable_grouping;
      isGrouping.value = data.enable_grouping;
      nextTick(() => {
        contentRef.value?.setConfigs(data.groups);
        groupContentRef.value?.setConfigs(data.groups);
      });
    },
    deleteNotExistedFields() {
      // 根据是否分组模式调用不同的过滤方法
      if (outputConfigEnableGrouping.value.enable_grouping) {
        // 分组模式
        groupContentRef.value?.deleteNotExistedFields();
      } else {
        // 非分组模式
        contentRef.value?.deleteNotExistedFields();
      }
    },
  });
</script>

<style lang="postcss" scoped>
.group-box {
  display: flex;
  gap: var(--bk-theme-space-16);
  align-items: center;
  font-size: 12px;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
}

.group-box > span:last-child {
  display: inline-flex;
  gap: var(--bk-theme-space-16);
  align-items: center;
}

.underline-dashed {
  text-decoration: underline;
  text-decoration-style: dashed;
  text-decoration-color: var(--bk-theme-border-strong);
  text-underline-offset: 4px;
}

.group-button {
  display: inline-flex;
  gap: var(--bk-theme-space-4);
  align-items: center;
  font-size: 12px;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.plus-circle {
  font-size: 16px;
  line-height: 16px;
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.plus-circle-tex {
  font-size: 12px;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;
}

.line {
  display: inline-block;
  width: 1px;
  height: 12px;
  background: var(--bk-theme-border-strong);
}
</style>
