import { useState } from 'react'
import { Link } from 'react-router-dom'

import { api, day, label, money, plural, useApi } from '../api.js'
import { Circled, Problem, Tick } from '../parts.jsx'

const ORDER = { different: 0, only_left: 1, only_right: 1, match: 2 }

export default function Compare() {
  const { data, error: loadError } = useApi('/documents?limit=200')
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const ready = data?.items.filter((d) => ['completed', 'needs_review'].includes(d.status)) ?? []
  const name = (id) => ready.find((d) => d.id === Number(id))?.file_name

  async function compare(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setResult(null)
    try {
      const answer = await api('/cross-check', { method: 'POST', json: { left_document_id: +left, right_document_id: +right } })
      answer.pairs.sort((a, b) => ORDER[a.result] - ORDER[b.result])
      setResult({ ...answer, leftName: name(left), rightName: name(right) })
    } catch (problem) {
      setError(problem)
    }
    setBusy(false)
  }

  const pick = (text, value, set, taken) => (
    <label>
      {text}
      <select required value={value} onChange={(e) => (set(e.target.value), setResult(null))}>
        <option value="">Choose a file</option>
        {ready.filter((d) => String(d.id) !== taken).map((d) => <option key={d.id} value={d.id}>{d.file_name}</option>)}
      </select>
    </label>
  )

  return (
    <>
      <h1>Compare two files</h1>
      <p className="lead">For example the invoices from a supplier and your own Excel list.</p>
      <Problem error={loadError} />
      {data && ready.length < 2 ? (
        <p className="empty">Two finished files are needed. <Link to="/files">Upload files</Link></p>
      ) : (
        <form className="pick" onSubmit={compare}>
          {pick('Left file', left, setLeft, right)}
          {pick('Right file', right, setRight, left)}
          <button className="main" disabled={busy}>{busy ? 'Comparing…' : 'Compare'}</button>
        </form>
      )}
      <Problem error={error} />
      {result && (
        <section aria-live="polite">
          <h2>
            {result.match} the same, {result.different} different, {plural(result.only_left + result.only_right, 'invoice')} in one file only
          </h2>
          <div className="scroll">
            <table className="facing">
              <thead><tr><th>{result.leftName}</th><th>{result.rightName}</th><th>Check</th></tr></thead>
              <tbody>
                {result.pairs.map((pair, i) => (
                  <tr key={i}>
                    <Side invoice={pair.left} pair={pair} />
                    <Side invoice={pair.right} pair={pair} />
                    <td>
                      {pair.result === 'match' ? <Tick /> : pair.result === 'different' ? (
                        pair.differences.filter((d) => d.kind === 'different').map((d) => (
                          <p className="pencil" key={d.field}>{label(d.field)}: {d.left} / {d.right}</p>
                        ))
                      ) : <p className="pencil">only in {pair.left ? result.leftName : result.rightName}</p>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  )
}

function Side({ invoice, pair }) {
  if (!invoice) return <td className="gap">not here</td>
  const wrong = pair.differences.some((d) => d.field === 'total' && d.kind === 'different')
  return (
    <td>
      <div className="side">
        <Link to={`/invoices/${invoice.id}`}>{invoice.invoice_number ?? 'No number'}</Link>
        <b className="number">{wrong ? <Circled>{money(invoice.total)}</Circled> : money(invoice.total)}</b>
        <small>{invoice.supplier_name ?? '–'}, {day(invoice.invoice_date)}</small>
      </div>
    </td>
  )
}
