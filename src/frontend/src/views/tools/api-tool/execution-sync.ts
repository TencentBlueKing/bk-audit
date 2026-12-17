import { isRunningStatus } from './execution-map';

type ExecutionListener = (detail: any, origin?: symbol) => void;

const listeners = new Set<ExecutionListener>();
const seenRank = new Map<string, number>();

const rankOf = (detail: any) => (isRunningStatus(detail?.status) ? 0 : 1);

/** 历史列表行只有摘要。只用来抬高状态序号和刷新列表上的状态、耗时，不能当作详情或广场结果。 */
export const executionListOrigin = Symbol('execution-list');

/** 任一处拿到执行详情后通知其他轮询面。已结束的状态不会被更早发出的进行中回包盖回去。 */
export const publishExecutionDetail = (detail: any, origin?: symbol) => {
  const id = String(detail?.execution_id || '');
  if (!id) return false;
  const rank = rankOf(detail);
  const previous = seenRank.get(id);
  if (previous != null && rank < previous) return false;
  seenRank.set(id, rank);
  listeners.forEach((listener) => listener(detail, origin));
  return true;
};

export const subscribeExecutionDetail = (listener: ExecutionListener) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
