import Link from 'next/link'
import { Sparkles } from 'lucide-react'
import { askAiHref, type AskAi } from '@/lib/askAi'

// Opens the unified chat with the question drafted and the right specialist pinned.
export default function AskAiLink({ ask, label = 'Ask AI', description }: { ask: AskAi; label?: string; description?: string }) {
  return (
    <Link className="ask-ai-link" href={askAiHref(ask)} aria-label={description ?? label} title={description ?? label}>
      <Sparkles size={13} aria-hidden="true" />
      <span>{label}</span>
    </Link>
  )
}
