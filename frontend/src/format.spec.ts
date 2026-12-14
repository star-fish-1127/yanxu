import { describe, expect, it } from 'vitest'
import { fmt, pct, shortDate, stateText, stateType } from './format'

describe('研究展示格式化', () => {
  it('区分缺数据、零值与百分比', () => {
    expect(fmt(null)).toBe('—')
    expect(fmt(0)).toBe('0.00')
    expect(pct(null)).toBe('—')
    expect(pct(0.1234)).toBe('12.34%')
    expect(shortDate('2026-12-12T10:00:00')).toBe('2026-12-12')
  })

  it('旧版公式与文本不显示 NaN 或 undefined', () => {
    expect(fmt('=B7/B6-1')).toBe('未重算')
    expect(fmt('待补')).toBe('待补')
    expect(fmt(Number.NaN)).toBe('—')
    expect(pct('=B7/B6-1')).toBe('—')
    expect(fmt(Number.POSITIVE_INFINITY)).toBe('—')
  })

  it('保持任务状态和风险样式一致', () => {
    expect(stateText.pending_review).toBe('待人工复核')
    expect(stateType('published')).toBe('success')
    expect(stateType('failed')).toBe('danger')
    expect(stateType('needs_data')).toBe('warning')
    expect(stateType('modeling')).toBe('info')
  })
})
