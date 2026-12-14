import { ClipboardList } from 'lucide-react'
import { money } from '@/lib/api'

export type BookOrder = {
  id: string
  symbol: string
  side: string | null
  quantity: number | null
  status: string
  fill_price: number | null
  limit_price: number | null
  quality?: string
}

type Props = {
  orders: BookOrder[]
  account: 'paper' | 'kotak'
  onCancel: (id: string) => void
}

export default function OrderBook({ orders, account, onCancel }: Props) {
  if (!orders.length) {
    return <div className="order-empty">
      <ClipboardList size={22} aria-hidden="true"/>
      {account === 'paper' ? 'No paper orders yet.' : 'No orders returned by Kotak.'}
    </div>
  }

  return <div className="order-book">
    <table aria-label={account === 'paper' ? 'Paper orders' : 'Kotak orders'}>
      <thead>
        <tr>
          <th scope="col">Instrument</th>
          <th scope="col">Side &amp; quantity</th>
          <th scope="col">Price</th>
          <th scope="col">Status</th>
          <th scope="col"><span className="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        {orders.map(order => {
          const price = order.fill_price ?? order.limit_price
          // The simulator stores integer paise. Kotak supplies rupees.
          const amount = price != null && account === 'paper' ? price / 100 : price
          const cancellable = order.status === 'OPEN' ||
            (account === 'kotak' && ['PENDING', 'TRIGGER_PENDING'].includes(order.status))
          return <tr key={order.id}>
            <td className="order-instrument">
              <strong>{order.symbol}</strong>
              <small>{order.id}{order.quality === 'partial' && ' · Partial data'}</small>
            </td>
            <td className="order-side">
              <strong data-side={order.side}>{order.side ?? 'Unknown'}</strong> · {order.quantity ?? 'Unavailable'}
            </td>
            <td className="order-price">
              {money(amount)}
              {price != null && <small>{order.fill_price != null ? 'Fill' : 'Limit'}</small>}
            </td>
            <td className="order-state"><span data-status={order.status}>{order.status.toLowerCase().replaceAll('_', ' ')}</span></td>
            <td className="order-action">
              {cancellable && <button type="button" aria-label={`Cancel ${order.symbol} order ${order.id}`}
                onClick={() => onCancel(order.id)}>Cancel</button>}
            </td>
          </tr>
        })}
      </tbody>
    </table>
  </div>
}
