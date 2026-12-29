export interface NoticeCiteField {
  fieldName: string;
  label: string;
  fieldType?: string;
  example?: string;
}

export const noticeRiskToken = (fieldName: string) => `risk.${fieldName}`;

export const noticeEventToken = (fieldName: string) => `event.${fieldName}`;

export const noticeRiskInsertText = (fieldName: string) => `{{${noticeRiskToken(fieldName)}}}`;

export const toNoticeCiteFields = (
  list: Array<{
    field_name?: string;
    display_name?: string;
    field_type?: string;
    example?: string;
  }> | undefined,
): NoticeCiteField[] => (list || [])
  .map((item): NoticeCiteField | null => {
    const fieldName = item.field_name || '';
    if (!fieldName) return null;
    return {
      fieldName,
      label: item.display_name || fieldName,
      fieldType: item.field_type,
      example: item.example,
    };
  })
  .filter((item): item is NoticeCiteField => !!item);

export const toSelectCiteFields = (
  list: Array<{
    raw_name?: string;
    display_name?: string;
    field_type?: string;
  }> | undefined,
): NoticeCiteField[] => (list || [])
  .map((item): NoticeCiteField | null => {
    const fieldName = item.raw_name || item.display_name || '';
    if (!fieldName) return null;
    return {
      fieldName,
      label: item.display_name || fieldName,
      fieldType: item.field_type,
    };
  })
  .filter((item): item is NoticeCiteField => !!item);

export const collectNoticeCiteKeys = (groups: {
  riskFields?: NoticeCiteField[];
  basicEventFields?: NoticeCiteField[];
  otherEventFields?: NoticeCiteField[];
}) => {
  const keys: string[] = [];
  (groups.riskFields || []).forEach((item) => {
    keys.push(noticeRiskToken(item.fieldName));
  });
  [...(groups.basicEventFields || []), ...(groups.otherEventFields || [])].forEach((item) => {
    keys.push(noticeEventToken(item.fieldName));
  });
  return keys;
};

export const collectEventFieldNames = (groups: {
  basicEventFields?: NoticeCiteField[];
  otherEventFields?: NoticeCiteField[];
}) => [...(groups.basicEventFields || []), ...(groups.otherEventFields || [])]
  .map(item => item.fieldName)
  .filter(Boolean);
