import { describe, expect, it } from 'vitest'
import { formatBytes, parseHighlightedSnippet } from '@/lib/format'

describe('format utilities', () => {
  it('formats byte sizes cleanly', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(1024)).toBe('1.00 KB')
    expect(formatBytes(15 * 1024 * 1024)).toBe('15.0 MB')
  })

  it('parses highlighted snippets safely without executing raw HTML', () => {
    const parts = parseHighlightedSnippet('直流<mark>电机</mark>与&lt;script&gt;alert(1)&lt;/script&gt;测试')
    expect(parts).toEqual([
      { text: '直流', highlighted: false },
      { text: '电机', highlighted: true },
      { text: '与<script>alert(1)</script>测试', highlighted: false },
    ])
  })
})
