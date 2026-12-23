import { ref } from 'vue';

import ToolManageService from '@service/tool-manage';

export type GameBusinessField = {
  rawName: string;
  dataSourceUid: string;
};

export type GameBusinessLabelMap = Record<string, string>;

export const gameBusinessLabelKey = (rawName: string, value: unknown) => (
  `${rawName}::${String(value)}`
);

export const collectGameBusinessFields = (list: any[] = []): GameBusinessField[] => list
  .filter(item => item?.field_category === 'game_business' && item?.raw_name)
  .map(item => ({
    rawName: String(item.raw_name),
    dataSourceUid: String(item?.selector_binding?.data_source_uid || item?.data_source?.uid || ''),
  }));

export const displayGameBusinessValue = (
  rawName: string | undefined,
  value: string,
  labels: GameBusinessLabelMap,
) => {
  if (!rawName || value === '') return value;
  return labels[gameBusinessLabelKey(rawName, value)] || value;
};

/** 历史和详情共用。空参拉游戏业务候选，失败时保持空表，展示回退到原始 ID。 */
export const createGameBusinessLabelCache = () => {
  const labels = ref<GameBusinessLabelMap>({});
  let inflight: Promise<void> | null = null;
  let loadedKey = '';
  let loadedOk = false;
  let ticket = 0;

  const reset = () => {
    ticket += 1;
    labels.value = {};
    inflight = null;
    loadedKey = '';
    loadedOk = false;
  };

  const ensure = (options: {
    fields: GameBusinessField[];
    toolUid?: string;
    locate: 'tool' | 'draft';
    scopeType?: string;
    scopeId?: string;
    sceneId?: number;
  }) => {
    if (!options.fields.length) {
      reset();
      return Promise.resolve();
    }
    const key = JSON.stringify({
      fields: options.fields,
      toolUid: options.toolUid || '',
      locate: options.locate,
      scopeType: options.scopeType || '',
      scopeId: options.scopeId || '',
      sceneId: options.sceneId || '',
    });
    if (loadedOk && loadedKey === key) return Promise.resolve();
    if (inflight && loadedKey === key) return inflight;
    loadedKey = key;
    loadedOk = false;
    const current = ticket;
    inflight = Promise.all(options.fields.map(async (field) => {
      const canQueryTool = options.locate === 'tool' && options.toolUid;
      if (!canQueryTool && !field.dataSourceUid) return { ok: false, items: [] as Array<{ rawName: string; value: unknown; label: unknown }> };
      try {
        const data = canQueryTool
          ? await ToolManageService.queryDataSource({
            uid: options.toolUid,
            raw_name: field.rawName,
            scope_type: options.scopeType,
            ...(options.scopeId ? { scope_id: options.scopeId } : {}),
            params: {},
          })
          : await ToolManageService.queryDataSource({
            data_source_uid: field.dataSourceUid,
            ...(options.sceneId ? { scene_id: options.sceneId } : {}),
            params: {},
          });
        return {
          ok: true,
          items: (data?.items || []).map(item => ({
            rawName: field.rawName,
            value: item.value,
            label: item.label,
          })),
        };
      } catch {
        return { ok: false, items: [] };
      }
    })).then((groups) => {
      if (current !== ticket) return;
      const next: GameBusinessLabelMap = {};
      groups.flatMap(group => group.items).forEach((item) => {
        if (item?.rawName == null || item.value == null || item.value === '') return;
        const label = item.label == null ? '' : String(item.label);
        if (!label) return;
        next[gameBusinessLabelKey(item.rawName, item.value)] = label;
      });
      labels.value = next;
      loadedOk = groups.every(group => group.ok);
    }).finally(() => {
      if (current === ticket) inflight = null;
    });
    return inflight;
  };

  return {
    labels,
    ensure,
    reset,
  };
};
