import { ref } from 'vue';

import BksecManageService from '@service/bksec-manage';

import type { BksecTicketPreviewRow } from '@model/bksec/ticket-preview';

import {
  mapRemotePreview,
  previewWarnings,
} from '@views/strategy-manage/strategy-create/components/step-bksec/local-preview';

export const useTicketPreview = () => {
  const loading = ref(false);
  const error = ref(false);
  const rows = ref<BksecTicketPreviewRow[]>([]);
  const warnings = ref<string[]>([]);
  let requestSeq = 0;

  const reset = () => {
    loading.value = false;
    error.value = false;
    rows.value = [];
    warnings.value = [];
  };

  const load = async (riskId: string) => {
    const id = String(riskId || '').trim();
    if (!id) {
      reset();
      return;
    }
    const seq = ++requestSeq;
    loading.value = true;
    error.value = false;
    try {
      const response = await BksecManageService.fetchTicketPreview({ risk_id: id });
      if (seq !== requestSeq) {
        return;
      }
      rows.value = mapRemotePreview({ response, fields: [] });
      warnings.value = previewWarnings(response);
      error.value = false;
    } catch {
      if (seq !== requestSeq) {
        return;
      }
      rows.value = [];
      warnings.value = [];
      error.value = true;
    } finally {
      if (seq === requestSeq) {
        loading.value = false;
      }
    }
  };

  return {
    loading,
    error,
    rows,
    warnings,
    load,
    reset,
  };
};
