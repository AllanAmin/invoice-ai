import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { api, day, isBusy, money, useApi } from '../api.js'
import { Problem, Progress, Status, Tick } from '../parts.jsx'

const LIMIT = 50

export default function File() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState(null)
  const file = useApi(`/documents/${id}`, isBusy)
  const doc = file.data
  // One more than shown, to know if there is a next page
  const invoices = useApi(doc && !isBusy(doc) ? `/documents/${id}/invoices?limit=${LIMIT + 1}&offset=${offset}` : null)
  useEffect(() => setOffset(0), [id])

  async function run(action) {
    setError(null)
    try {
      await action()
    } catch (problem) {
      setError(problem)
    }
  }
  const remove = () =>
    confirm(`Delete "${doc.file_name}" and everything read from it? This cannot be undone.`) &&
    run(async () => {
      await api(`/documents/${id}`, { method: 'DELETE' })
      navigate('/files')
    })
  const again = () => run(async () => (await api(`/documents/${id}/reprocess`, { method: 'POST' }), file.reload()))

  if (!doc) return <Problem error={file.error} />
  const list = invoices.data
  const more = list?.length > LIMIT
  return (
    <>
      <p className="back"><Link to="/files">Files</Link></p>
      <div className="title">
        <h1>{doc.file_name}</h1>
        {isBusy(doc) ? <Progress doc={doc} /> : <Status doc={doc} />}
      </div>
      <div className="actions">
        <a className="button" href={`/api/documents/${id}/file`} target="_blank" rel="noreferrer">Open the original</a>
        {doc.status === 'failed' && <button onClick={again}>Try again</button>}
        {!isBusy(doc) && <button className="danger" onClick={remove}>Delete</button>}
      </div>
      <Problem error={error || file.error || invoices.error} />
      {doc.error && <p className="pencil">{doc.error}</p>}

      {list?.length === 0 && !doc.error && <p className="empty">No invoices were found in this file.</p>}
      {list?.length > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>Page</th><th>Invoice</th><th>Supplier</th><th>Date</th><th className="number">Total</th><th>Check</th></tr></thead>
            <tbody>
              {list.slice(0, LIMIT).map((inv) => (
                <tr key={inv.id}>
                  <td>{inv.page_from === inv.page_to ? inv.page_from : `${inv.page_from}–${inv.page_to}`}</td>
                  <td><Link to={`/invoices/${inv.id}`}>{inv.invoice_number ?? 'No number'}</Link></td>
                  <td>{inv.supplier_name ?? '–'}</td>
                  <td className="nowrap">{day(inv.invoice_date)}</td>
                  <td className="number">{money(inv.total)} <small>{inv.currency}</small></td>
                  <td>{inv.needs_review ? <span className="pencil">{inv.issues.find((i) => i.severity === 'error')?.message}</span> : <Tick />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(offset > 0 || more) && (
        <div className="pager">
          <button disabled={offset === 0} onClick={() => setOffset(offset - LIMIT)}>Previous</button>
          <span>{offset + 1}–{offset + Math.min(list?.length ?? 0, LIMIT)}</span>
          <button disabled={!more} onClick={() => setOffset(offset + LIMIT)}>Next</button>
        </div>
      )}
    </>
  )
}
