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
  <div class="render-form-serach-key">
    <div
      class="box-row"
      :style="boxRowStyle">
      <template
        v-for="(fieldItem, fieldName) in defaultFieldList"
        :key="`${fieldName}-${fieldConfigVersion}`">
        <render-field-config
          ref="fieldConfigRef"
          :base-config="localFiledConfig"
          class="box-column"
          :model="localSearchModel"
          :name="fieldName"
          @change="handleChange" />
      </template>
      <div class="show-more-condition-btn">
        <bk-button
          class="more-condition-text"
          text
          theme="primary"
          @click="handleShowMore">
          {{ t('更多选项') }}
          <audit-icon
            :class="{ active: isShowMore }"
            style=" margin-left: 4px;"
            type="angle-double-down" />
        </bk-button>
      </div>
    </div>
    <template v-if="isShowMore">
      <div
        class="box-row"
        :style="boxRowStyle">
        <template
          v-for="(fieldItem, fieldName) in moreFieldList"
          :key="`${fieldName}-${fieldConfigVersion}`">
          <render-field-config
            ref="fieldConfigRef"
            :base-config="localFiledConfig"
            class="box-column"
            :model="localSearchModel"
          :name="fieldName"
          @change="handleChange"
          @delete-field="handleDeleteField" />
        </template>
      </div>
      <!-- 新版查询不支持此参数 -->
      <div
        v-if="!isDoris.enabled"
        class="box-row">
        <render-field-config
          v-for="(fieldItem, fieldName) in queryStringField"
          :key="`${fieldName}-${fieldConfigVersion}`"
          ref="fieldConfigRef"
          :base-config="localFiledConfig"
          :model="localSearchModel"
          :name="fieldName"
          @change="handleChange" />
      </div>
    </template>
    <!-- 添加其他条件 -->
    <search-cascader
      :data="list"
      :delete-field-name="deleteFieldName"
      :filed-config="localFiledConfig"
      :model-value="cascaderSelectedNodes"
      @select="handleCascaderSelect" />
    <!-- <div>
      <BkCheckbox>查询敏感数据</BkCheckbox>
    </div> -->
    <div
     
      style="display: flex; margin-top: var(--bk-theme-space-16)">
      <bk-button
       
        :loading="isQueryLoading"
        theme="primary"
        @click="handleSubmit" style="margin-right: var(--bk-theme-space-8)">
        {{ t('查询') }}
      </bk-button>
      <bk-button
       
        @click="handleResetClick" style="margin-right: var(--bk-theme-space-8)">
        {{ t('重置') }}
      </bk-button>
      <bk-button
       
        @click="() => isShowDataExport = !isShowDataExport" style="margin-right: var(--bk-theme-space-8)">
        {{ t('导出') }}
      </bk-button>
      <bk-popover
        ref="favouriteQueryRef"
        :is-show="isShow"
        placement="bottom"
        theme="light"
        trigger="click"
        @after-hidden="handleAfterHidden">
        <bk-button
         
          @click="handleFavouriteQuery" style="margin-right: var(--bk-theme-space-8)">
          {{ t('收藏此条件') }}
        </bk-button>
        <template #content>
          <div class="favourite-query-name">
            <span style="padding: 0 20px;">{{ t('收藏名称') }}</span>
            <div
              class="favourite-name-control"
              :class="{ 'is-error': favouriteNameError }">
              <bk-input
                v-model="favouriteSearch.name"
                :placeholder="t('请输入收藏名称')"
                style="width: 250px;"
                @input="favouriteNameError = ''" />
              <p
                v-if="favouriteNameError"
                class="favourite-name-error">
                {{ favouriteNameError }}
              </p>
            </div>
          </div>
          <div class="favourite-query-pop-bth">
            <bk-button
             
              size="small"
              theme="primary"
              @click="handleSubmitFavourite" style="margin-right: var(--bk-theme-space-8)">
              {{ t('确定') }}
            </bk-button>
            <bk-button
              size="small"
              @click="handleCancel">
              {{ t('取消') }}
            </bk-button>
          </div>
        </template>
      </bk-popover>
      <bk-select
        filterable
        :placeholder="t('请选择已收藏条件')"
        style="width: 400px;"
        @select="handleSelectFavourite">
        <bk-option
          v-for="(item, index) in favouriteQueryList"
          :id="item.id"
          :key="index"
          class="favourite-item"
          :name="item.config_name">
          {{ item.config_name }}
          <audit-popconfirm
            :confirm-handler="()=>handleDeleteFavourite(item.id)"
            :content="t('删除后将不可找回')"
            :title="t('确认删除该收藏条件吗？')">
            <audit-icon
              class="favourite-item-close-icon"
              type="close" />
          </audit-popconfirm>
        </bk-option>
      </bk-select>
      <!-- <BkButton>添加跟踪策略</BkButton> -->
    </div>
    <!-- 数据导出 -->
    <data-export
      v-model:is-show="isShowDataExport"
      :data="list" />
  </div>
</template>
<script setup lang="ts">
  import dayjs from 'dayjs';
  import _ from 'lodash';
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import AccountManageService from '@service/account-manage';
  import EsQueryService from '@service/es-query';
  import MetaManageService from '@service/meta-manage';

  import AccountModel from '@model/account/account';

  import { conditionKeyHasUnsupportedJsonKey, LOG_JSON_KEY_MESSAGE } from '../utils/log-json-key';
  import DataExport from './data-export/index.vue';
  import filedConfig from './render-field-config/config';
  import RenderFieldConfig from './render-field-config/index.vue';
  import SearchCascader from './search-cascader/index.vue';

  import useFeature from '@/hooks/use-feature';
  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';
  import useUrlSearch from '@/hooks/use-url-search';

  interface CascaderNode {
    allow_operators: string[]
    category?: string
    children: CascaderNode[]
    disabled: boolean
    dynamic_content: boolean
    id: string
    isJson: boolean
    level: number
    name: string
    isEdit: boolean
    isOpen: boolean;
  }

  interface Props {
    modelValue: Record<string, any>
    loading?: boolean
  }

  interface Emits {
    (e: 'update:modelValue', value: Record<string, any>): void,
    (e: 'submit'): void,
    (e: 'reset'): void,
  }
  interface UrlCondition {
    field: {
      raw_name: string;
      keys?: string[];
    };
    operator?: string;
    filters?: Array<string | number>;
  }

  interface Exposes {
    clearValue: () => void;
    resetFieldConfig: () => void;
  }

  const props = withDefaults(defineProps<Props>(), {
    loading: false,
  });
  const emits = defineEmits<Emits>();

  const { t } = useI18n();
  const { messageSuccess } = useMessage();
  const localQueryLoading = ref(false);
  const isQueryLoading = computed(() => localQueryLoading.value || props.loading);
  const { feature: isDoris } = useFeature('enable_doris');
  const { getSearchParamsPost } = useUrlSearch();
  const urlPostParams = getSearchParamsPost('conditions');
  const getPendingUrlConditions = (): UrlCondition[] => {
    if (!urlPostParams.conditions) {
      return [];
    }
    const rawConditions = _.isArray(urlPostParams.conditions)
      ? urlPostParams.conditions
      : [urlPostParams.conditions];
    return rawConditions.flatMap((item: UrlCondition | UrlCondition[]) => (
      _.isArray(item) ? item : [item]
    )).filter((condition: UrlCondition) => Boolean(condition?.field?.raw_name));
  };
  const pendingUrlConditions = ref<UrlCondition[]>(getPendingUrlConditions());

  const isShow = ref(false);
  const favouriteQueryRef = ref();

  const isShowDataExport = ref(false);

  const localSearchModel = ref<Record<string, any>>({});
  const favouriteSearch = ref<Record<string, any>>({});
  const favouriteNameError = ref('');
  const fieldConfigRef = ref();
  const isShowMore = ref(false);

  const deleteFieldName = ref('');

  // 字段配置版本号，切换场景时递增以强制子组件重新挂载、重新请求接口数据
  const fieldConfigVersion = ref(0);

  const defaultFieldKeys = new Set(Object.keys(filedConfig));
  const localFiledConfig = ref(filedConfig);
  // eslint-disable-next-line max-len
  const allFieldNameList = computed(() => Object.keys(localFiledConfig.value) as Array<keyof typeof localFiledConfig.value>);
  const defaultFieldList = computed(() => allFieldNameList.value.slice(0, 7).reduce((result, fieldName) => ({
    ...result,
    [fieldName]: localFiledConfig.value[fieldName],
  }), {}));
  const moreFieldList = computed(() => allFieldNameList.value.slice(7).reduce((result, fieldName) => {
    if (fieldName === 'query_string') {
      return result;
    }
    return {
      ...result,
      [fieldName]: localFiledConfig.value[fieldName],
    };
  }, {}));

  const queryStringField = {
    query_string: localFiledConfig.value.query_string,
  };

  const list = ref<CascaderNode[]>([]);
  // 链接回填的「添加其他条件」选中项，需与搜索项保持一致
  const cascaderSelectedNodes = ref<CascaderNode[]>([]);

  // eslint-disable-next-line max-len
  const convertToCascaderList = (arr: any[], level = 1, parentIds: string[] = []): CascaderNode[] => (Array.isArray(arr) ? arr.map((item: any) => {
    const currentId = item?.field_name ?? '';
    // 创建包含所有父级ID的数组
    const fullIds = level === 1 ?  [currentId] : [...parentIds, currentId];

    const children = item && item.property && Array.isArray(item.property.sub_keys)
      ? convertToCascaderList(item.property.sub_keys, level + 1, fullIds)
      : [];
    const newItem = {
      allow_operators: item?.allow_operators || [],
      children,
      category: item?.category ?? '',
      dynamic_content: item.property?.dynamic_content ?? false,
      disabled: false,
      id: level === 1 ? currentId : fullIds,
      isJson: item?.is_json ?? false,
      level,
      name: item?.description ?? item?.field_alias ?? '',
      isEdit: false,
      isOpen: false,
    };
    newItem.id = Array.isArray(newItem.id) ? JSON.stringify(newItem.id) : newItem.id;
    return newItem;
  }) : []);

  // 获取自定义检索字段
  const {
    data: SearchConfigList,
  } = useRequest(EsQueryService.fetchSearchConfig, {
    defaultValue: [],
    manual: true,
    onSuccess: () => {
      list.value = convertToCascaderList(SearchConfigList.value);
      if (pendingUrlConditions.value.length) {
        const conditions = [...pendingUrlConditions.value];
        pendingUrlConditions.value = [];
        // 等树数据 disabled 计算完成后再写入 filedConfig，避免自定义字段被误禁用
        nextTick(() => {
          initCustomFieldsFromUrl(conditions);
          emits('submit');
        });
      }
    },
  });

  const {
    data: userInfo,
  } = useRequest(AccountManageService.fetchUserInfo, {
    defaultValue: new AccountModel(),
    manual: true,
    onSuccess: () => {
      fetchFavouriteQueryList({
        scene: 'search_config',
        created_by: userInfo.value.username,
      });
    },
  });

  // 获取收藏搜索条件列表
  const {
    run: fetchFavouriteQueryList,
    data: favouriteQueryList,
  } = useRequest(MetaManageService.fetchFavouriteQueryList, {
    defaultValue: [],
  });

  // 新增收藏搜索条件
  const {
    run: favouriteQueryCreate,
  } = useRequest(MetaManageService.favouriteQueryCreate, {
    defaultValue: {},
    onSuccess: () => {
      messageSuccess(t('收藏成功'));
      fetchFavouriteQueryList({
        scene: 'search_config',
        created_by: userInfo.value.username,
      });
      favouriteQueryRef.value.hide();
    },
  });

  // 更新收藏搜索条件
  const {
    run: favouriteQueryUpdate,
  } = useRequest(MetaManageService.favouriteQueryUpdate, {
    defaultValue: {},
    onSuccess: () => {
      messageSuccess(t('更新成功'));
      fetchFavouriteQueryList({
        scene: 'search_config',
        created_by: userInfo.value.username,
      });
      favouriteQueryRef.value.hide();
    },
  });

  // 删除收藏搜索条件
  const {
    run: favouriteQueryDelete,
  } = useRequest(MetaManageService.favouriteQueryDelete, {
    defaultValue: {},
    onSuccess: () => {
      messageSuccess(t('删除成功'));
      fetchFavouriteQueryList({
        scene: 'search_config',
        created_by: userInfo.value.username,
      });
    },
  });

  const findNodeNameByKey = (nodes: CascaderNode[], searchKey: string): string | null => {
    for (const node of nodes) {
      if (node.id === searchKey) {
        return node.name;
      }
      if (node.children?.length) {
        const found = findNodeNameByKey(node.children, searchKey);
        if (found) {
          return found;
        }
      }
    }
    return null;
  };

  const findNodeById = (nodes: CascaderNode[], id: string): CascaderNode | null => {
    for (const node of nodes) {
      if (node.id === id) {
        return node;
      }
      if (node.children?.length) {
        const found = findNodeById(node.children, id);
        if (found) {
          return found;
        }
      }
    }
    return null;
  };

  const getCustomFieldLabel = (key: string) => {
    const foundName = findNodeNameByKey(list.value, key);
    if (foundName) {
      return foundName;
    }
    try {
      const parsedKey = JSON.parse(key);
      if (Array.isArray(parsedKey) && parsedKey.length > 0) {
        const [rawName, ...keys] = parsedKey;
        // 手写子字段不在配置树中时，用父字段中文名 + keys 拼出与手动添加一致的标签
        const parentName = findNodeNameByKey(list.value, rawName) || rawName;
        return keys.length ? `${parentName}/${keys.join('/')}` : parentName;
      }
    } catch (e) {
      // ignore
    }
    return key;
  };

  const markUnsupportedJsonKey = (key: string) => {
    const config = localFiledConfig.value[key];
    if (!config || !conditionKeyHasUnsupportedJsonKey(key)) {
      return;
    }
    config.message = LOG_JSON_KEY_MESSAGE;
    config.validator = () => false;
  };

  const getConditionFieldKey = (condition: UrlCondition) => {
    const { raw_name: rawName, keys = [] } = condition.field || {};
    if (keys.length) {
      return JSON.stringify([rawName, ...keys]);
    }
    return rawName;
  };

  // 将链接中的手写子字段挂回级联树，保证下拉勾选态与手动添加一致
  const ensureUrlCustomNodeInList = (key: string, label: string) => {
    let parsedKey: string[];
    try {
      parsedKey = JSON.parse(key);
    } catch {
      return findNodeById(list.value, key);
    }
    if (!Array.isArray(parsedKey) || parsedKey.length < 2) {
      return findNodeById(list.value, key);
    }
    const existed = findNodeById(list.value, key);
    if (existed) {
      return existed;
    }
    const parent = findNodeById(list.value, parsedKey[0]);
    if (!parent) {
      return null;
    }
    const newNode: CascaderNode = {
      allow_operators: [],
      children: [],
      category: parent.category,
      dynamic_content: false,
      disabled: true,
      id: key,
      isJson: false,
      level: (parent.level || 1) + 1,
      name: label,
      isEdit: false,
      isOpen: false,
    };
    parent.children = parent.children || [];
    parent.children.push(newNode);
    parent.isOpen = true;
    return newNode;
  };

  const initCustomFieldsFromUrl = (conditions: UrlCondition[]) => {
    let hasCustomField = false;
    const selectedNodes: CascaderNode[] = [];
    conditions.forEach((condition) => {
      if (!condition?.field?.raw_name) {
        return;
      }
      const key = getConditionFieldKey(condition);
      if (defaultFieldKeys.has(key)) {
        return;
      }
      const label = getCustomFieldLabel(key);
      if (!localFiledConfig.value[key]) {
        hasCustomField = true;
        localFiledConfig.value[key] = {
          label,
          type: 'string',
          required: false,
          canClose: true,
          customField: true,
          operator: condition.operator || 'like',
        };
      } else if (localFiledConfig.value[key].customField) {
        localFiledConfig.value[key].label = label;
      }
      markUnsupportedJsonKey(key);
      const node = ensureUrlCustomNodeInList(key, localFiledConfig.value[key].label);
      if (node && !selectedNodes.some(item => item.id === key)) {
        selectedNodes.push(node);
      }
    });
    if (hasCustomField) {
      isShowMore.value = true;
    }
    // 触发级联树刷新，带上手写子节点；选中项按 id 重新取引用，避免 clone 后失效
    list.value = _.cloneDeep(list.value);
    cascaderSelectedNodes.value = selectedNodes
      .map(item => findNodeById(list.value, item.id))
      .filter((item): item is CascaderNode => Boolean(item));
  };

  // 处理级联选择器选中事件，添加搜索项
  const handleCascaderSelect = (selectArr: CascaderNode[]) => {
    cascaderSelectedNodes.value = selectArr;
    // 先检查并删除不在 selectArr 中的自定义字段
    const selectIds = selectArr.map(item => item.id).filter(Boolean);
    Object.keys(localFiledConfig.value).forEach((key) => {
      const config = localFiledConfig.value[key];
      if (config.customField && !selectIds.includes(key)) {
        // 如果是自定义字段且不在当前选中的数组中，则删除
        delete localFiledConfig.value[key];
      }
    });

    // 循环 selectArr 创建配置项
    selectArr.forEach((item) => {
      if (item && item.id) {
        // 判断 localFiledConfig.value 中是否已经存在该 id
        if (!localFiledConfig.value[item.id]) {
          // 如果不存在，则添加搜索项
          localFiledConfig.value[item.id] = {
            label: item.name,
            type: 'string',
            required: false,
            canClose: true,
            customField: true,
            operator: 'like', // 默认like
          };
          markUnsupportedJsonKey(item.id);
        }
      }
    });
    // 新增字段落在默认 7 项之后，需展开更多选项才能看到，否则用户会以为勾选未生效
    const defaultVisibleIds = allFieldNameList.value.slice(0, 7).map(id => String(id));
    if (selectArr.some(item => item?.id && !defaultVisibleIds.includes(item.id))) {
      isShowMore.value = true;
    }
  };

  // 删除搜索项
  const handleDeleteField = (fieldName: keyof typeof localFiledConfig.value) => {
    deleteFieldName.value = fieldName;
    // 删除对应的搜索项配置
    delete localFiledConfig.value[fieldName];
    // 清除 searchModel 中对应字段的值
    delete localSearchModel.value[fieldName];
    // 同步更新到父组件并触发搜索
    emits('update:modelValue', localSearchModel.value);
    emits('submit');
    nextTick(() => {
      deleteFieldName.value = '';
    });
  };

  const handleAfterHidden = (value: { isShow: boolean}) => {
    isShow.value = value.isShow;
    if (!value.isShow) {
      favouriteNameError.value = '';
    }
  };

  // 收藏搜索条件
  const handleFavouriteQuery = () => {
    favouriteNameError.value = '';
    favouriteSearch.value = _.cloneDeep(localSearchModel.value);
  };

  // 确认收藏搜索条件
  const handleSubmitFavourite = () => {
    const favouriteName = String(favouriteSearch.value.name || '').trim();
    if (!favouriteName) {
      favouriteNameError.value = t('请输入收藏名称');
      return;
    }
    favouriteNameError.value = '';
    favouriteSearch.value.name = favouriteName;
    // 查找是否存在同名的收藏条件
    const existingItem = favouriteQueryList.value.find(item => item.config_name === favouriteName);

    if (existingItem) {
      // 如果存在，使用该项的实际 id 进行更新
      favouriteQueryUpdate({
        id: existingItem.id, // 使用实际的 id
        scene: 'search_config',
        config_name: favouriteSearch.value.name,
        config_content: localSearchModel.value,
      });
    } else {
      // 如果不存在，创建新的收藏条件
      favouriteQueryCreate({
        scene: 'search_config',
        config_name: favouriteSearch.value.name,
        config_content: localSearchModel.value,
      });
    }
  };

  const handleCancel = () => {
    favouriteQueryRef.value.hide();
  };

  const handleSelectFavourite = (id: number) => {
    const item = favouriteQueryList.value.find((item: any) => item.id === id);
    if (item) {
      localSearchModel.value = item.config_content;

      // 先清空所有 isFavourite 为 true 的元素
      Object.keys(localFiledConfig.value).forEach((key) => {
        if (localFiledConfig.value[key]?.isFavourite === true) {
          delete localFiledConfig.value[key];
        }
      });

      // 对比 localSearchModel 和 localFiledConfig
      // 如果 localSearchModel 有的键在 localFiledConfig 中不存在，则添加
      Object.keys(localSearchModel.value).forEach((key) => {
        // 排除 datetime_origin 字段
        if (key !== 'datetime_origin' && !localFiledConfig.value[key]) {
          // 添加到 localFiledConfig
          localFiledConfig.value[key] = {
            label: (() => {
              // 尝试在 list.value 中查找匹配的节点
              const findNodeByKey = (nodes: CascaderNode[], searchKey: string): string | null => {
                for (const node of nodes) {
                  if (node.id === searchKey) {
                    return node.name;
                  }
                  if (node.children && node.children.length > 0) {
                    const found: string | null = findNodeByKey(node.children, searchKey);
                    if (found) return found;
                  }
                }
                return null;
              };

              // 在 list.value 中查找
              const foundName = findNodeByKey(list.value, key);
              return foundName || (() => {
                try {
                  const parsedKey = JSON.parse(key);
                  if (Array.isArray(parsedKey) && parsedKey.length > 0) {
                    const [rawName, ...keys] = parsedKey;
                    const parentName = findNodeByKey(list.value, rawName) || rawName;
                    return keys.length ? `${parentName}/${keys.join('/')}` : parentName;
                  }
                  return key;
                } catch (e) {
                  return key;
                }
              })();
            })(),
            type: 'string',
            required: false,
            canClose: true,
            isFavourite: true,
            operator: 'like', // 默认like
          };
          markUnsupportedJsonKey(key);
        }
      });
    }
  };

  const handleDeleteFavourite = (id: number) => favouriteQueryDelete({
    id,
  });

  watch(() => props.loading, (loading) => {
    if (!loading) {
      localQueryLoading.value = false;
    }
  });

  // 同步外部值的改动
  watch(() => props.modelValue, () => {
    localSearchModel.value = props.modelValue;
  }, {
    immediate: true,
  });

  // 显示更多搜索条件
  const handleShowMore = () => {
    isShowMore.value = !isShowMore.value;
  };
  // 搜索项值改变
  const handleChange = (fieldName: string, value: any) => {
    localSearchModel.value = {
      ...localSearchModel.value,
      [fieldName]: value,
    };
  };
  // 提交搜索
  const handleSubmit = () => {
    localQueryLoading.value = true;
    Object.keys(localFiledConfig.value).forEach(markUnsupportedJsonKey);
    const getValues = fieldConfigRef.value.map((item: any) => item.getValue());
    Promise.all(getValues).then(() => {
      emits('update:modelValue', localSearchModel.value);
      emits('submit');
    })
      .catch(() => {
        localQueryLoading.value = false;
      });
  };
  // 重置：与表格「清空搜索条件」一致，清空条件并重新查询
  const handleResetClick = () => {
    emits('reset');
  };
  // 重置所有搜索条件
  const handleReset = () => {
    localSearchModel.value = {
      datetime: [
        dayjs(Date.now() - 900000).format('YYYY-MM-DD HH:mm:ss'),
        dayjs().format('YYYY-MM-DD HH:mm:ss'),
      ],
      datetime_origin: [
        'now-15m',
        'now',
      ],
    };
  };

  // 重置字段配置到初始状态（清除自定义字段、收藏字段等）
  const resetFieldConfig = () => {
    Object.keys(localFiledConfig.value).forEach((key) => {
      if (!defaultFieldKeys.has(key)) {
        delete localFiledConfig.value[key];
      }
    });
    fieldConfigVersion.value += 1;  // 递增版本号，强制子组件重新挂载
  };

  // 清空搜索值和字段配置（场景切换时调用）
  const clearValue = () => {
    handleReset();
    resetFieldConfig();
    isShowMore.value = false;
    cascaderSelectedNodes.value = [];
    emits('update:modelValue', localSearchModel.value);
    emits('submit');
  };

  defineExpose<Exposes>({
    clearValue,
    resetFieldConfig,
  });

  const boxRowStyle = ref({
    'grid-template-columns': 'repeat(4, 1fr)',
  });

  const init = () => {
    const windowInnerWidth = window.innerWidth;
    boxRowStyle.value = windowInnerWidth < 1720 ? {
      'grid-template-columns': 'repeat(3, 1fr)',
    } : {
      'grid-template-columns': 'repeat(4, 1fr)',
    };
  };
  const resizeHandler = _.throttle(init, 100);

  onMounted(() => {
    init();
    window.addEventListener('resize', resizeHandler);
  });
  onBeforeUnmount(() => {
    window.removeEventListener('resize', resizeHandler);
  });
</script>
<style lang="postcss">
  .render-form-serach-key {
    position: relative;
    padding: var(--bk-theme-space-16) var(--bk-theme-space-24);

    .box-row {
      display: grid;
      margin-bottom: var(--bk-theme-space-12);
      grid-template-columns: repeat(4, 1fr);
      gap: var(--bk-theme-space-16) var(--bk-theme-space-16);

      .box-column {
        display: inline-block;
      }
    }

    .show-more-condition-btn {
      display: inline-block;
      margin-top: var(--bk-theme-space-32);

      .more-condition-text {
        font-size: var(--bk-theme-font-size-sm);
      }

      .active {
        transform: rotateZ(-180deg);
        transition: all .15s;
      }
    }
  }

  .favourite-query-name {
    display: flex;
    align-items: flex-start;
    margin-bottom: var(--bk-theme-space-8);
  }

  .favourite-name-control {
    display: flex;
    flex-direction: column;
  }

  .favourite-name-control.is-error .bk-input,
  .favourite-name-control.is-error .bk-input.is-focused,
  .favourite-name-control.is-error .bk-input:hover:not(.is-disabled):not(.is-simplicity):not(.is-focused) {
    border-color: var(--bk-theme-color-danger-2);
  }

  .favourite-name-error {
    margin: 4px 0 0;
    font-size: 12px;
    line-height: 16px;
    color: var(--bk-theme-color-danger-2);
  }

  .favourite-query-pop-bth {
    display: flex;
    height: 42px;
    align-items: center;
    justify-content: flex-end;
  }

  .favourite-item {
    justify-content: space-between;

    .favourite-item-close-icon {
      display: none;
    }

    &:hover {
      .favourite-item-close-icon {
        display: block;
      }
    }
  }
</style>
