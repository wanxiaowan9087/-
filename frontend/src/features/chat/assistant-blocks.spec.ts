import { describe, expect, it } from 'vitest'
import { toAssistantBlocks } from './assistant-blocks'

describe('assistant answer blocks', () => {
  it('renders the reported manual response as a heading and actual table', () => {
    const blocks = toAssistantBlocks('X9-EDGE 使用说明：\n\n## 1. 型号定位\n\n| 项目 | 说明 |\n| --- | --- |\n| 型号 | X9-EDGE 曜石 Edge |\n| 适合场景 | 家具较多、墙角灰尘明显 |\n\n地面杂物收纳仍是安全前提。')
    expect(blocks).toEqual([
      { kind: 'paragraph', text: 'X9-EDGE 使用说明：' },
      { kind: 'heading', text: '1. 型号定位' },
      { kind: 'table', headers: ['项目', '说明'], rows: [['型号', 'X9-EDGE 曜石 Edge'], ['适合场景', '家具较多、墙角灰尘明显']] },
      { kind: 'paragraph', text: '地面杂物收纳仍是安全前提。' },
    ])
  })

  it('keeps punctuation inside table cells and supports CRLF and escaped pipes', () => {
    const blocks = toAssistantBlocks('| 频率 | 操作 |\r\n| :--- | ---: |\r\n| 每周 | 擦拭传感器。检查 A\\|B。 |')
    expect(blocks[0]).toEqual({ kind: 'table', headers: ['频率', '操作'], rows: [['每周', '擦拭传感器。\n\n检查 A|B。']] })
  })

  it('keeps incomplete streamed tables as text until the delimiter arrives', () => {
    expect(toAssistantBlocks('| 频率 | 操作 |').every(block => block.kind === 'paragraph')).toBe(true)
    expect(toAssistantBlocks('| 频率 | 操作 |\n| --- | --- |')[0]?.kind).toBe('table')
  })

  it('does not interpret retrieved HTML as markup and preserves ordinary list numbering', () => {
    expect(toAssistantBlocks('<img src=x onerror=alert(1)>')[0]).toEqual({ kind: 'paragraph', text: '<img src=x onerror=alert(1)>' })
    expect(toAssistantBlocks('- 第一项\n\n- 第二项')).toEqual([
      { kind: 'paragraph', text: '1. 第一项' }, { kind: 'paragraph', text: '2. 第二项' },
    ])
  })
})
