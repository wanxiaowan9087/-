import { toAssistantParagraphs, formatAssistantContent } from './content-redaction'

export type AssistantBlock =
  | { kind: 'paragraph'; text: string }
  | { kind: 'heading'; text: string }
  | { kind: 'table'; headers: string[]; rows: string[][] }

function cells(line: string): string[] {
  return line.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '')
    .split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, '|'))
}

function tableHeader(lines: string[], index: number): boolean {
  const header = lines[index] ?? ''
  const separator = lines[index + 1] ?? ''
  if (!header.includes('|') || !separator.includes('|')) return false
  const columns = cells(separator)
  return columns.length >= 2 && columns.length === cells(header).length
    && columns.every(column => /^:?-{3,}:?$/.test(column))
}

// Parse only the block types the chat supports. All strings are rendered with
// Vue interpolation; retrieved HTML, links and event handlers stay inert text.
export function toAssistantBlocks(content: string): AssistantBlock[] {
  const lines = content.replace(/\r\n?/g, '\n').split('\n')
  const blocks: AssistantBlock[] = []
  let prose: string[] = []
  const flush = () => {
    // Keep the existing paragraph/list numbering across each prose segment.
    blocks.push(...toAssistantParagraphs(prose.join('\n'))
      .map(text => ({ kind: 'paragraph' as const, text })))
    prose = []
  }
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index] ?? ''
    if (tableHeader(lines, index)) {
      flush()
      const headers = cells(line).map(formatAssistantContent)
      const rows: string[][] = []
      index += 2
      while (index < lines.length && lines[index]?.trim() && lines[index]?.includes('|')) {
        const row = cells(lines[index] ?? '')
        if (row.length !== headers.length) break
        rows.push(row.map(formatAssistantContent))
        index += 1
      }
      blocks.push({ kind: 'table', headers, rows })
      index -= 1
    } else {
      const heading = line.match(/^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$/)
      if (heading?.[1]) {
        flush()
        blocks.push({ kind: 'heading', text: formatAssistantContent(heading[1]) })
      } else {
        prose.push(line)
      }
    }
  }
  flush()
  return blocks
}
