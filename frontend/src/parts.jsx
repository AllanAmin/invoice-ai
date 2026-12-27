// Small pieces used on several pages.
import { useRef, useState } from 'react'

import { isBusy, uploadFiles } from './api.js'

// Pencil marks, drawn by hand on purpose
export function Tick() {
  return (
    <svg className="tick" viewBox="0 0 24 20" role="img" aria-label="Correct">
      <path d="M2.5 11.2c2 1.6 3.9 3.7 5.4 6.2C11 10.800 15.600 5.600 21.800 2.300" />
    </svg>
  )
}

export function Circled({ children }) {
  return (
    <span className="circled">
      {children}
      <svg viewBox="0 0 120 44" preserveAspectRatio="none" aria-hidden="true">
        <path d="M88 5C58-1 14 2 5 18c-8 15 26 23 58 22 33-1 56-10 53-23C113 5 74 1 40 6" />
      </svg>
    </span>
  )
}

const STATUS = {
  queued: 'Waiting',
  processing: 'Reading',
  completed: 'Checked',
  needs_review: 'Needs review',
  failed: 'Failed',
}

export function Status({ doc }) {
  return <span className={`status ${doc.status}`}>{STATUS[doc.status]}</span>
}

// Two passes over the pages: first the text is read, then the invoices are found
export function Progress({ doc }) {
  if (!isBusy(doc)) return null
  const total = doc.page_count || 0
  const share = total ? (doc.pages_done + doc.pages_extracted) / (2 * total) : 0
  const step = !total ? 'Opening' : doc.pages_done < total ? `Reading page ${doc.pages_done} of ${total}` : 'Finding invoices'
  return (
    <span className="progress">
      <span className="bar" role="progressbar" aria-valuenow={Math.round(share * 100)} aria-valuemin="0" aria-valuemax="100">
        <span style={{ transform: `scaleX(${share})` }} />
      </span>
      {doc.status === 'queued' ? 'Waiting for its turn' : step}
    </span>
  )
}

export function Problem({ error }) {
  return error ? (
    <p className="problem" role="alert">
      {error.message}
    </p>
  ) : null
}

export function Pager({ total, limit, offset, onChange }) {
  if (total <= limit) return null
  return (
    <div className="pager">
      <button disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        Previous
      </button>
      <span>
        {offset + 1}–{Math.min(offset + limit, total)} of {total.toLocaleString('en-US')}
      </span>
      <button disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next
      </button>
    </div>
  )
}

export function Upload({ onDone }) {
  const input = useRef(null)
  const [over, setOver] = useState(false)
  const [sending, setSending] = useState(0)
  const [results, setResults] = useState([])
  const [error, setError] = useState(null)

  async function send(list) {
    const files = [...list]
    if (!files.length || sending) return
    setSending(files.length)
    setError(null)
    setResults([])
    try {
      setResults(await uploadFiles(files))
    } catch (problem) {
      setError(problem)
    } finally {
      setSending(0)
      input.current.value = ''
      onDone?.()
    }
  }

  const refused = results.filter((r) => r.result !== 'accepted')
  return (
    <div>
      <div
        className={`tray ${over ? 'over' : ''}`}
        onDragOver={(e) => (e.preventDefault(), setOver(true))}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => (e.preventDefault(), setOver(false), send(e.dataTransfer.files))}
      >
        <input
          ref={input}
          id="files"
          type="file"
          multiple
          accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv"
          onChange={(e) => send(e.target.files)}
        />
        <label htmlFor="files" className="button main">
          {sending ? `Sending ${sending}…` : 'Choose files'}
        </label>
        <p>
          or drop them here. PDF, JPG, PNG, TIFF, Excel or CSV, up to 200 MB each.
        </p>
      </div>
      <Problem error={error} />
      {refused.length > 0 && (
        <ul className="refused">
          {refused.map((r, i) => (
            <li key={i}>
              <b>{r.file_name}</b> {r.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
