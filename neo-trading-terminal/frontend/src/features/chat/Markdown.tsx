import MarkdownRenderer from 'react-markdown'
import remarkGfm from 'remark-gfm'

const numericCell = /^[−+\-]?\s*₹?\s*[\d,]+(?:\.\d+)?%?$/

export default function Markdown({ content }: { content: string }) {
  return <div className="chat-formatted-body chat-markdown">
    <MarkdownRenderer
      skipHtml
      remarkPlugins={[remarkGfm]}
      disallowedElements={['img', 'script', 'iframe', 'input']}
      components={{
        table: ({ children }) => <div className="md-table-scroll" role="region" aria-label="Answer table" tabIndex={0}><table>{children}</table></div>,
        td: ({ children }) => {
          const value = typeof children === 'string' ? children.trim() : ''
          const numeric = numericCell.test(value)
          const direction = numeric && value.startsWith('+') ? 'positive' : numeric && /^[-−]/.test(value) ? 'negative' : ''
          return <td className={numeric ? `numeric ${direction}` : undefined}>{children}</td>
        },
        code: ({ children }) => <code className="chat-inline-code">{children}</code>,
      }}
    >{content}</MarkdownRenderer>
  </div>
}
