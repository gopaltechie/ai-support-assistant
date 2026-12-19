export type Block =
  | { kind: 'p'; text: string }
  | { kind: 'ul'; items: string[] }
  | { kind: 'ol'; items: string[] }

export function toBlocks(text: string): Block[] {
  const blocks: Block[] = []
  let current: Block | null = null
  const flush = () => {
    if (current) blocks.push(current)
    current = null
  }
  for (const raw of text.replace(/\r\n/g, '\n').split('\n')) {
    const line = raw.trimEnd()
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line)
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line)
    if (line.trim() === '') {
      flush()
    } else if (bullet || numbered) {
      const kind = bullet ? 'ul' : 'ol'
      const item = (bullet ?? numbered)![1]
      if (current && current.kind === kind) current.items.push(item)
      else {
        flush()
        current = { kind, items: [item] }
      }
    } else if (current && current.kind === 'p') {
      current.text += ' ' + line.trim()
    } else {
      flush()
      current = { kind: 'p', text: line.trim() }
    }
  }
  flush()
  return blocks
}
