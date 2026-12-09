import { useEffect, type JSX } from 'react'
import { X } from 'lucide-react'
import { useMarketStore } from '@/stores/marketStore'
import { useQuotes } from '@/lib/useQuotes'
import TradeTicket from '@/components/TradeTicket'

export default function OrderDrawer(): JSX.Element | null {
  const orderDrawer = useMarketStore((s) => s.orderDrawer)
  const closeOrderDrawer = useMarketStore((s) => s.closeOrderDrawer)

  const instrument = orderDrawer.instrument
  const { quotes } = useQuotes(instrument ? [instrument.id] : [])
  const quote = instrument ? quotes[instrument.id] : undefined

  useEffect(() => {
    if (!orderDrawer.isOpen) return

    const originalOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        closeOrderDrawer()
      }
    }

    window.addEventListener('keydown', handleKeyDown)

    return () => {
      document.body.style.overflow = originalOverflow
      window.removeEventListener('keydown', handleKeyDown)
    }
  }, [orderDrawer.isOpen, closeOrderDrawer])

  if (!orderDrawer.isOpen || !instrument) {
    return null
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label={`Order ticket for ${instrument.symbol}`}
    >
      {/* Backdrop overlay */}
      <div
        className="order-drawer-backdrop fixed inset-0"
        onClick={closeOrderDrawer}
        aria-hidden="true"
      />

      {/* Slide-over right edge panel */}
      <aside
        className="order-drawer-sheet relative z-10 w-full max-w-md h-full flex flex-col overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Drawer header */}
        <div className="order-drawer-heading flex items-center justify-between gap-3 px-5 py-4 sticky top-0 z-20">
          <strong className="min-w-0 break-words">{instrument.symbol}</strong>
          <button
            type="button"
            onClick={closeOrderDrawer}
            className="p-2 rounded-lg"
            aria-label="Close order drawer"
          >
            <X size={18} />
          </button>
        </div>

        {/* Drawer content: TradeTicket */}
        <div className="p-4 flex-1">
          <TradeTicket
            key={`${instrument.id}-${orderDrawer.initialSide}`}
            instrument={instrument}
            quote={quote}
            initialSide={orderDrawer.initialSide}
          />
        </div>
      </aside>
    </div>
  )
}
