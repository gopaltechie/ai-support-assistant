import type { ReactNode } from 'react'
import { toBlocks } from '@/lib/blocks'

/**
 * A deliberately small renderer for assistant text: paragraphs, lists, **bold**, `code` and [n]
 * citation markers. It builds React nodes directly, so model output is never parsed as HTML.
 */
export function RichText({
  text,
  onCite,
  maxCitation,
}: {
  text: string
  onCite?: (index: number) => void
  maxCitation: number
}) {
  const blocks = toBlocks(text)
  return (
    <div className="space-y-2 leading-relaxed">
      {blocks.map((block, i) => {
        if (block.kind === 'ul')
          return (
            <ul key={i} className="list-disc space-y-1 pl-5">
              {block.items.map((item, j) => (
                <li key={j}>{inline(item, onCite, maxCitation)}</li>
              ))}
            </ul>
          )
        if (block.kind === 'ol')
          return (
            <ol key={i} className="list-decimal space-y-1 pl-5">
              {block.items.map((item, j) => (
                <li key={j}>{inline(item, onCite, maxCitation)}</li>
              ))}
            </ol>
          )
        return <p key={i}>{inline(block.text, onCite, maxCitation)}</p>
      })}
    </div>
  )
}

const TOKEN = /(\*\*[^*]+\*\*|`[^`]+`|\[\d{1,2}\])/g

function inline(
  text: string,
  onCite: ((index: number) => void) | undefined,
  maxCitation: number,
): ReactNode[] {
  return text.split(TOKEN).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4)
      return <strong key={i}>{part.slice(2, -2)}</strong>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2)
      return (
        <code key={i} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]">
          {part.slice(1, -1)}
        </code>
      )
    const cite = /^\[(\d{1,2})\]$/.exec(part)
    if (cite) {
      const index = Number(cite[1])
      // Only markers that point at a real citation become buttons; stray "[7]" stays text.
      if (onCite && index >= 1 && index <= maxCitation)
        return (
          <button
            key={i}
            type="button"
            onClick={() => onCite(index)}
            className="mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded bg-primary/10 px-1 align-baseline text-[0.7rem] font-medium text-primary hover:bg-primary/20 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            aria-label={`Open source ${index}`}
          >
            {index}
          </button>
        )
    }
    return part
  })
}
