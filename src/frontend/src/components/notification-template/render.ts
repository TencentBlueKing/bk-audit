const VARIABLE_PATTERN = /\{\{\s*([\s\S]+?)\s*\}\}/g;

const parseVariable = (inner: string) => {
  const splitAt = inner.indexOf('|');
  const token = (splitAt >= 0 ? inner.slice(0, splitAt) : inner).trim();
  const filters = splitAt >= 0 ? inner.slice(splitAt + 1) : '';
  const fallback = filters.match(/default\(\s*(['"])(.*?)\1\s*\)/);
  return {
    token,
    fallback: fallback ? fallback[2] : '',
  };
};

export function collectVariables(content: string) {
  const keys: string[] = [];
  const pattern = new RegExp(VARIABLE_PATTERN.source, 'g');
  let matched = pattern.exec(content);
  while (matched) {
    const { token } = parseVariable(matched[1]);
    if (token) {
      keys.push(token);
    }
    matched = pattern.exec(content);
  }
  return keys;
}

export function unknownVariables(content: string, allowed: Set<string>) {
  return [...new Set(collectVariables(content).filter(key => !allowed.has(key)))];
}

export function hasUnclosedVariable(content: string) {
  let start = content.indexOf('{{');
  while (start >= 0) {
    const end = content.indexOf('}}', start + 2);
    if (end < 0) {
      return true;
    }
    start = content.indexOf('{{', end + 2);
  }
  return false;
}

export function renderTemplate(content: string, samples: Record<string, string>, allowed: Set<string>) {
  const rendered = content.replace(new RegExp(VARIABLE_PATTERN.source, 'g'), (_all, inner: string) => {
    const { token, fallback } = parseVariable(inner);
    if (!allowed.has(token)) {
      return fallback || '';
    }
    return samples[token] || fallback || '';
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
