import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { amountText, api, label, moment, useApi } from '../api.js'
import { Problem, Tick } from '../parts.jsx'

const TEXT = ['invoice_number', 'invoice_date', 'supplier_name', 'customer_name', 'currency']
const MONEY = ['subtotal', 'tax', 'total']
const LINE = ['description', 'quantity', 'unit_price', 'amount']
const clean = (value) => value.replaceAll(',', '').trim()

// The invoice as text for the input boxes
function toForm(invoice) {
  const form = Object.fromEntries([...TEXT, ...MONEY].map((name) => [name, invoice[name] ?? '']))
  form.lines = invoice.line_items.map((item) => ({
    description: item.description ?? '',
    quantity: amountText(item.quantity),
    unit_price: amountText(item.unit_price),
    amount: item.amount ?? '',
  }))
  return form
}

// Only what the person changed
function changes(form, saved) {
  const body = {}
  for (const name of TEXT) if (form[name] !== saved[name]) body[name] = form[name].trim() || null
  if (body.currency) body.currency = body.currency.toUpperCase()
  for (const name of MONEY) if (clean(form[name]) !== saved[name]) body[name] = clean(form[name]) || null
  if (JSON.stringify(form.lines) !== JSON.stringify(saved.lines)) {
    body.line_items = form.lines
      .filter((line) => LINE.some((name) => line[name].trim()))
      .map((line) => ({
        description: line.description.trim() || null,
        ...Object.fromEntries(LINE.slice(1).map((name) => [name, clean(line[name]) || null])),
      }))
  }
  return body
}

export default function Review({ onChange }) {
  const { id } = useParams()
  const loaded = useApi(`/invoices/${id}`)
  if (!loaded.data) return <Problem error={loaded.error} />
  return <Sheet key={id} first={loaded.data} onChange={onChange} />
}

function Sheet({ first, onChange }) {
  const navigate = useNavigate()
  const [invoice, setInvoice] = useState(first)
  const [form, setForm] = useState(() => toForm(first))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState('')
  const body = changes(form, toForm(invoice))
  const changed = Object.keys(body).length > 0
  const typed = JSON.stringify(body)
  const [live, setLive] = useState(null) // the problems with the typed values, before saving
  const issues = (changed && live) || invoice.issues
  const fits = changed && !error && live && !live.some((issue) => issue.severity === 'error')

  // Check again shortly after the last key, so the notes always fit what is in the boxes
  useEffect(() => {
    if (!changed) {
      setLive(null)
      setError(null)
      return
    }
    let old = false
    const timer = setTimeout(async () => {
      try {
        const answer = await api(`/invoices/${invoice.id}/check`, { method: 'POST', json: JSON.parse(typed) })
        if (!old) (setLive(answer), setError(null))
      } catch (problem) {
        if (!old) setError(problem)
      }
    }, 400)
    return () => {
      old = true // a newer value was typed, or it was saved
      clearTimeout(timer)
    }
  }, [typed, changed, invoice.id])

  const set = (name, value) => (setDone(''), setForm((old) => ({ ...old, [name]: value })))
  const setLine = (index, name, value) =>
    set('lines', form.lines.map((line, i) => (i === index ? { ...line, [name]: value } : line)))

  async function save(approve) {
    setBusy(true)
    setError(null)
    try {
      const answer = await api(`/invoices/${invoice.id}`, { method: 'PATCH', json: { ...body, approve } })
      if (approve) {
        const waiting = await api('/invoices?needs_review=true&limit=1')
        return navigate(waiting.items.length ? `/invoices/${waiting.items[0].id}` : '/')
      }
      onChange()
      setInvoice(answer)
      setForm(toForm(answer))
      setDone(answer.needs_review ? 'Saved. Something still does not fit.' : 'Saved. Everything fits now.')
    } catch (problem) {
      setError(problem)
    }
    setBusy(false)
  }

  // A note under the value it is about; the rest goes to the top
  const notes = (name) => issues.filter((issue) => issue.field === name)
  const wrongLines = new Set(notes('line_items').map((note) => Number(note.message.match(/^Line (\d+):/)?.[1])))
  const shown = [...TEXT, ...MONEY, 'line_items']
  const other = issues.filter((issue) => !shown.includes(issue.field))
  const field = (name, type = 'text') => (
    <div className={`field ${notes(name).some((n) => n.severity === 'error') ? 'wrong' : ''}`}>
      <label htmlFor={name}>{label(name)}</label>
      <input
        id={name}
        type={type}
        value={form[name]}
        inputMode={MONEY.includes(name) ? 'decimal' : undefined}
        aria-describedby={notes(name).length ? `${name}-note` : undefined}
        onChange={(e) => set(name, e.target.value)}
      />
      <Notes id={`${name}-note`} list={notes(name)} />
    </div>
  )

  return (
    <>
      <p className="back"><Link to="/invoices">Invoices</Link> / <Link to={`/files/${invoice.document_id}`}>{invoice.file_name}</Link></p>
      <div className="title">
        <h1>{invoice.invoice_number ?? 'Invoice without a number'}</h1>
        {!invoice.needs_review && !changed && (
          <span className="ok"><Tick /> {invoice.reviewed_by ? `Approved by ${invoice.reviewed_by}` : 'All checks passed'}</span>
        )}
      </div>
      <Notes list={other} />

      <div className="review">
        <Original invoice={invoice} />
        <form className="sheet" onSubmit={(e) => (e.preventDefault(), changed && save(false))}>
          <div className="fields">
            {field('invoice_number')}
            {field('invoice_date', 'date')}
            {field('supplier_name')}
            {field('customer_name')}
          </div>

          <h2>Lines</h2>
          {form.lines.length > 0 && (
            <div className="scroll">
              <table className="lines">
                <thead><tr><th>Description</th><th className="number">Qty</th><th className="number">Price</th><th className="number">Amount</th><th /></tr></thead>
                <tbody>
                  {form.lines.map((line, index) => (
                    <tr key={index} className={wrongLines.has(index + 1) ? 'wrong' : ''}>
                      {LINE.map((name) => (
                        <td key={name}>
                          <input
                            className={name === 'description' ? '' : 'number'}
                            aria-label={`${label(name)}, line ${index + 1}`}
                            title={line[name]}
                            value={line[name]}
                            onChange={(e) => setLine(index, name, e.target.value)}
                          />
                        </td>
                      ))}
                      <td><button type="button" className="quiet" aria-label={`Remove line ${index + 1}`} onClick={() => set('lines', form.lines.filter((_, i) => i !== index))}>×</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Notes list={notes('line_items')} />
          <button type="button" className="quiet" onClick={() => set('lines', [...form.lines, Object.fromEntries(LINE.map((n) => [n, '']))])}>Add a line</button>

          <div className="sums">
            {field('currency')}
            {MONEY.map((name) => <div key={name} className={name}>{field(name)}</div>)}
          </div>

          <Problem error={error} />
          <div className="actions">
            <button className={changed ? 'main' : ''} disabled={!changed || busy}>Save and check again</button>
            {(invoice.needs_review || changed) && (
              <button type="button" className={changed ? '' : 'main'} disabled={busy} onClick={() => save(true)}>
                Approve as it is
              </button>
            )}
            <span role="status">{fits ? 'Everything fits. Save to keep it.' : done}</span>
          </div>
        </form>
      </div>

      {invoice.corrections.length > 0 && (
        <section>
          <h2>Changes made by people</h2>
          <ul className="ledger history">
            {invoice.corrections.map((c, i) => (
              <li key={i}>
                <b>{label(c.field)}</b>
                <span className="grow">
                  {c.field === 'line_items' ? 'Lines were edited' : <><del>{c.old_value ?? 'empty'}</del> <ins>{c.new_value ?? 'empty'}</ins></>}
                </span>
                <small>{c.user}, {moment(c.created_at)}</small>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

function Notes({ id, list }) {
  return list.length === 0 ? null : (
    <ul className="notes" id={id}>
      {list.map((note, i) => <li key={i} className={note.severity === 'error' ? 'pencil' : 'hint'}>{note.message}</li>)}
    </ul>
  )
}

function Original({ invoice }) {
  const [page, setPage] = useState(invoice.page_from)
  const [failed, setFailed] = useState(false)
  const [large, setLarge] = useState(false)
  const picture = ['pdf', 'jpg', 'png', 'tiff'].includes(invoice.file_type) && !failed
  const text = useApi(picture ? null : `/documents/${invoice.document_id}/pages?limit=1&offset=${page - 1}`)
  useEffect(() => setFailed(false), [page])

  return (
    <section className="original" aria-label="Original">
      {picture ? (
        <button type="button" className={`paper ${large ? 'large' : ''}`} onClick={() => setLarge(!large)} aria-label={large ? 'Make the page smaller' : 'Make the page larger'}>
          <img src={`/api/documents/${invoice.document_id}/pages/${page}/image`} alt={`Page ${page} of ${invoice.file_name}`} onError={() => setFailed(true)} />
        </button>
      ) : (
        <pre className="paper" tabIndex="0">{text.data?.[0]?.text ?? (text.error ? text.error.message : '')}</pre>
      )}
      {invoice.page_to > invoice.page_from && (
        <div className="pager">
          <button disabled={page <= invoice.page_from} onClick={() => setPage(page - 1)}>Previous</button>
          <span>Page {page}, invoice is on {invoice.page_from}–{invoice.page_to}</span>
          <button disabled={page >= invoice.page_to} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      )}
    </section>
  )
}
