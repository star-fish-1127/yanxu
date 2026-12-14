export const fmt = (value: unknown, digits = 2) => {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (Number.isFinite(numeric)) return numeric.toFixed(digits)
  if (typeof value === 'string') return value.startsWith('=') ? '未重算' : value
  return '—'
}
export const pct = (value: unknown, digits = 2) => {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  return Number.isFinite(numeric) ? `${(numeric * 100).toFixed(digits)}%` : '—'
}
export const shortDate = (value?: string) => value?.slice(0, 10) || '—'
export const stateText: Record<string, string> = { queued: '排队中', resolving: '解析证券', collecting: '收集证据', modeling: '模型计算', validating: '质量验收', pending_review: '待人工复核', published: '已发布', needs_data: '待补资料', failed: '失败', cancelled: '已取消', rejected: '已退回', passed: '通过' }
export const stateType = (state: string) => state === 'published' || state === 'passed' ? 'success' : state === 'failed' || state === 'rejected' ? 'danger' : state === 'needs_data' || state === 'pending_review' ? 'warning' : 'info'
