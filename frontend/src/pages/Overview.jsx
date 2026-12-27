import { Link } from 'react-router-dom'

import { isBusy, label, money, plural, useApi, useFinished } from '../api.js'
import { Circled, Problem, Progress, Status, Tick, Upload } from '../parts.jsx'

const RULES = {
  missing: 'A value is missing',
  total_mismatch: 'Subtotal and tax do not give the total',
  lines_mismatch: 'Lines do not add up to the subtotal',
  line_amount: 'Quantity × price is not the amount',
  duplicate: 'Same invoice twice',
  not_in_document: 'Value not printed in the file',
  future_date: 'Date in the future',
  tax_too_high: 'Tax is too high',
}

export default function Overview({ stats: s, error, onChange }) {
  const files = useApi('/documents?limit=6', (list) => list.items.some(isBusy))
  const waiting = useApi('/invoices?needs_review=true&limit=1')

  useFinished(files.data, () => (onChange(), waiting.reload()))

  const next = waiting.data?.items[0]
  const problems = Object.entries(s?.problems ?? {})
  const most = Math.max(1, ...problems.map(([, count]) => count))

  return (
    <>
      <Problem error={files.error || error} />
      {s && (
        <section className="headline">
          {s.invoices === 0 ? (
            <h1>Upload your first invoices</h1>
          ) : s.needs_review ? (
            <h1><Circled>{s.needs_review}</Circled> of {plural(s.invoices, 'invoice')} {s.needs_review === 1 ? 'needs' : 'need'} a second look</h1>
          ) : (
            <h1>{s.invoices === 1 ? 'The invoice is' : `All ${plural(s.invoices, 'invoice')} are`} in order <Tick /></h1>
          )}
          {next && <Link className="button main" to={`/invoices/${next.id}`}>Start reviewing</Link>}
        </section>
      )}

      <Upload onDone={files.reload} />

      {files.data?.total > 0 && (
        <section>
          <div className="title">
            <h2>Latest files</h2>
            <Link to="/files">All {plural(files.data.total, 'file')}</Link>
          </div>
          <ul className="ledger">
            {files.data.items.map((doc) => (
              <li key={doc.id}>
                <Link className="grow" to={`/files/${doc.id}`}>{doc.file_name}</Link>
                {isBusy(doc) ? <Progress doc={doc} /> : <Status doc={doc} />}
              </li>
            ))}
          </ul>
        </section>
      )}

      {s?.invoices > 0 && (
        <div className="two">
          {problems.length > 0 && (
            <section>
              <h2>What is wrong</h2>
              <ul className="ledger">
                {problems.map(([rule, count]) => (
                  <li key={rule}>
                    <span className="grow">{RULES[rule] ?? label(rule)}</span>
                    <span className="strokes" aria-hidden="true"><i style={{ width: `${(count / most) * 100}%` }} /></span>
                    <b>{count}</b>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {Object.keys(s.totals).length > 0 && (
            <section>
              <h2>Invoice totals</h2>
              <ul className="ledger">
                {Object.entries(s.totals).map(([currency, total]) => (
                  <li key={currency}><span className="grow">{currency}</span><b className="number">{money(total)}</b></li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </>
  )
}
