import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { day, money, plural, useApi } from '../api.js'
import { Pager, Problem, Tick } from '../parts.jsx'

const LIMIT = 25
const FILTERS = [
  ['date_from', 'From date', 'date'],
  ['date_to', 'To date', 'date'],
  ['total_from', 'Total from', 'number'],
  ['total_to', 'Total to', 'number'],
]

export default function Invoices() {
  const [params, setParams] = useSearchParams()
  const q = params.get('q') ?? ''
  const meaning = params.get('by') === 'meaning'
  const filters = Object.fromEntries(FILTERS.map(([name]) => [name, params.get(name) ?? '']))
  const filtered = Object.values(filters).some(Boolean)
  const waiting = params.get('show') === 'review'
  const offset = Number(params.get('from')) || 0
  const [text, setText] = useState(q)
  const query = new URLSearchParams({ 
    limit: LIMIT,
    offset,
    ...Object.fromEntries(Object.entries({ q, by: meaning && q ? 'meaning' : '', ...filters }).filter(([, v]) => v)),
    ...(waiting && { needs_review: true }),
  })
  const { data, error } = useApi(`/invoices?${query}`)

  function go(next) {
    const all = { q, by: meaning ? 'meaning' : '', show: waiting ? 'review' : '', ...filters, from: 0, ...next }
    setParams(Object.fromEntries(Object.entries(all).filter(([, v]) => v)), { replace: !('from' in next) })
  }
  // Search shortly after the last key, not on every key
  useEffect(() => {
    if (text.trim() === q) return
    const timer = setTimeout(() => go({ q: text.trim() }), 300)
    return () => clearTimeout(timer)
  }, [text])

  return (
    <>
      <h1>Invoices</h1>
      <div className="search">
        <input
          type="search"
          aria-label="Search invoices"
          placeholder={meaning ? 'Describe it, for example: office supplies' : 'Number, name or product'}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <label className="check">
          <input type="checkbox" checked={meaning} onChange={(e) => go({ by: e.target.checked ? 'meaning' : '' })} />
          Search by meaning
        </label>
      </div>
      <div className="filters">
        <button aria-pressed={!waiting} onClick={() => go({ show: '' })}>All</button>
        <button aria-pressed={waiting} onClick={() => go({ show: 'review' })}>Needs review</button>
        <details open={filtered || undefined}>
          <summary>Date and amount</summary>
          <div className="range">
            {FILTERS.map(([name, title, type]) => (
              <label key={name}>
                {title}
                <input type={type} step="any" value={filters[name]} onChange={(e) => go({ [name]: e.target.value })} />
              </label>
            ))}
            {filtered && <button className="quiet" onClick={() => go(Object.fromEntries(FILTERS.map(([n]) => [n, ''])))}>Clear</button>}
          </div>
        </details>
      </div>
      <Problem error={error} />
      {data?.total === 0 && <p className="empty">{q || filtered ? 'Nothing found. Try other words or fewer filters.' : waiting ? 'Nothing is waiting for review.' : 'No invoices yet.'}</p>}
      {data?.total > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>Invoice</th><th>Supplier</th><th>Customer</th><th>Date</th><th className="number">Total</th><th>File</th><th>Check</th></tr></thead>
            <tbody>
              {data.items.map((inv) => (
                <tr key={inv.id}>
                  <td><Link to={`/invoices/${inv.id}`}>{inv.invoice_number ?? 'No number'}</Link></td>
                  <td>{inv.supplier_name ?? '–'}</td>
                  <td>{inv.customer_name ?? '–'}</td>
                  <td className="nowrap">{day(inv.invoice_date)}</td>
                  <td className="number">{money(inv.total)} <small>{inv.currency}</small></td>
                  <td><Link className="soft" to={`/files/${inv.document_id}`}>{inv.file_name}</Link></td>
                  <td className="nowrap">{inv.needs_review ? <span className="pencil">{plural(inv.problems, 'problem')}</span> : <Tick />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && <Pager total={data.total} limit={LIMIT} offset={offset} onChange={(from) => go({ from })} />}
    </>
  )
}
