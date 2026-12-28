import type { Citation } from '@/api/types'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

export function CitationDialog({
  citation,
  onClose,
}: {
  citation: Citation | null
  onClose: () => void
}) {
  return (
    <Dialog open={citation !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        {citation && (
          <>
            <DialogHeader>
              <DialogTitle>{citation.document_title}</DialogTitle>
              <DialogDescription>
                Source {citation.index}
                {citation.location ? ` · ${citation.location}` : ''} · {citation.source_path}
              </DialogDescription>
            </DialogHeader>
            <blockquote className="max-h-72 overflow-y-auto rounded-lg border-l-2 border-primary/40 bg-muted/50 p-3 text-sm leading-relaxed whitespace-pre-wrap">
              {citation.snippet}
            </blockquote>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
