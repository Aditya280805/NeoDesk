import type { ReactNode } from 'react'

// Renders the small markdown subset the specialists write: paragraphs, headings,
// bullet and numbered lists, tables, bold, italic and inline code. No HTML is trusted.

function inline(text: string, keyPrefix = ''): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g)
  return parts.map((part, i) => {
    const key = `${keyPrefix}${i}`
    if (!part) return null
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={key}>{inline(part.slice(2, -2), key)}</strong>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return <code key={key}>{part.slice(1, -1)}</code>
    if (((part.startsWith('*') && part.endsWith('*')) || (part.startsWith('_') && part.endsWith('_'))) && part.length > 2) return <em key={key}>{part.slice(1, -1)}</em>
    return part
  })
}

const BULLET = /^\s*(?:[-*•])\s+(.*)$/
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/

function cells(line: string) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim())
}

export default function AnswerBody({ text }: { text: string }) {
  const lines = (text || '').replace(/\r\n/g, '\n').split('\n')
  const blocks: ReactNode[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()
    if (!trimmed) { i++; continue }

    if (trimmed.startsWith('|') && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1])) {
      const head = cells(trimmed)
      const rows: string[][] = []
      i += 2
      while (i < lines.length && lines[i].trim().startsWith('|')) rows.push(cells(lines[i++]))
      blocks.push(
        <div className="answer-table" key={`t${i}`}>
          <table>
            <thead><tr>{head.map((h, k) => <th key={k}>{inline(h)}</th>)}</tr></thead>
            <tbody>{rows.map((r, n) => <tr key={n}>{head.map((_, k) => <td key={k}>{inline(r[k] ?? '')}</td>)}</tr>)}</tbody>
          </table>
        </div>)
      continue
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(trimmed)
    if (heading) {
      blocks.push(<h4 className="answer-heading" key={`h${i}`}>{inline(heading[2].replace(/^\d+[.)]\s*/, ''))}</h4>)
      i++
      continue
    }

    for (const [pattern, Tag] of [[BULLET, 'ul'], [NUMBERED, 'ol']] as const) {
      if (pattern.test(line)) {
        const items: ReactNode[] = []
        while (i < lines.length && pattern.test(lines[i])) {
          const indent = /^\s*/.exec(lines[i])![0].length
          const body = pattern.exec(lines[i])![1]
          items.push(<li key={i} className={indent >= 2 ? 'nested' : undefined}>{inline(body, `${i}-`)}</li>)
          i++
        }
        blocks.push(<Tag key={`l${i}`}>{items}</Tag>)
        break
      }
    }
    if (BULLET.test(line) || NUMBERED.test(line)) continue
    if (/^\s*(?:[-*_]\s*){3,}$/.test(trimmed)) { i++; continue }

    const para: string[] = [trimmed]
    i++
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|\|)/.test(lines[i].trim()) && !BULLET.test(lines[i]) && !NUMBERED.test(lines[i])) {
      para.push(lines[i].trim())
      i++
    }
    blocks.push(<p key={`p${i}`}>{inline(para.join(' '))}</p>)
  }
  return <div className="answer-body">{blocks}</div>
}
