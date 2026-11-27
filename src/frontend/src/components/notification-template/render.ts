export function collectVariables(content: string) {
  const keys: string[] = [];
  const pattern = /\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}/g;
  let matched = pattern.exec(content);
  while (matched) {
    keys.push(matched[1]);
    matched = pattern.exec(content);
  }
  return keys;
}

export function unknownVariables(content: string, allowed: Set<string>) {
  return [...new Set(collectVariables(content).filter(key => !allowed.has(key)))];
}

export function renderTemplate(content: string, samples: Record<string, string>, allowed: Set<string>) {
  const rendered = content.replace(/\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}/g, (_all, key: string) => {
    if (!allowed.has(key)) {
      return '';
    }
    return samples[key] ?? '';
  });
  return rendered
    .split('\n')
    .filter((line) => {
      const plain = line.replace(/<[^>]+>/g, '').trim();
      if (!plain) {
        return false;
      }
      return !/^[^:：]{0,12}[:：]\s*$/.test(plain);
    })
    .join('\n');
}

export function textLength(content: string) {
  return Array.from(content).length;
}

export interface PreviewPiece {
  type: 'title' | 'field' | 'text' | 'action';
  label: string;
  value: string;
  color: string;
}

export function parsePreview(body: string): PreviewPiece[] {
  const pieces: PreviewPiece[] = [];
  body.split('\n').forEach((raw) => {
    const line = raw.trim();
    if (!line) {
      return;
    }
    const title = line.match(/^\*\*(.+)\*\*$/);
    if (title) {
      pieces.push({ type: 'title', label: '', value: title[1].replace(/<[^>]+>/g, ''), color: '' });
      return;
    }
    const field = line.match(/^>([^：:]+)[：:]\s*(?:<font\s+color=["']([^"']+)["']>)?(.*?)(?:<\/font>)?$/);
    if (field) {
      pieces.push({
        type: 'field',
        label: `${field[1]}：`,
        value: field[3].replace(/<[^>]+>/g, ''),
        color: field[2] || '',
      });
      return;
    }
    const action = line.match(/^\[([^\]]+)\]\((.+)\)$/);
    if (action) {
      pieces.push({ type: 'action', label: action[1], value: action[2], color: '' });
      return;
    }
    pieces.push({ type: 'text', label: '', value: line.replace(/<[^>]+>/g, ''), color: '' });
  });
  return pieces;
}

export function smsBilling(content: string) {
  const length = textLength(content);
  if (length === 0) {
    return { length, segments: 0 };
  }
  if (length <= 70) {
    return { length, segments: 1 };
  }
  return { length, segments: Math.ceil(length / 67) };
}

export function voiceSeconds(content: string) {
  const length = textLength(content);
  if (length === 0) {
    return 0;
  }
  return Math.max(1, Math.ceil(length / 4));
}
