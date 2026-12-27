import { Link, useSearchParams } from 'react-router-dom'

import { isBusy, moment, useApi, useFinished } from '../api.js'
import { Pager, Problem, Progress, Status, Upload } from '../parts.jsx'

const FILTERS = [['', 'All'], ['needs_review', 'Needs review'], ['completed', 'Checked'], ['failed', 'Failed']]
const LIMIT = 25

export default function Files({ onChange }) {
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const offset = Number(params.get('from')) || 0
  const { data, error, reload } = useApi(
    `/documents?limit=${LIMIT}&offset=${offset}${status && `&status=${status}`}`,
    (list) => list.items.some(isBusy),
  )
  useFinished(data, onChange)
  const go = (next) => setParams(Object.fromEntries(Object.entries({ status, from: 0, ...next }).filter(([, v]) => v)))

  return (
    <>
      <h1>Files</h1>
      <Upload onDone={reload} />
      <div className="filters" role="group" aria-label="Show">
        {FILTERS.map(([value, text]) => (
          <button key={value} aria-pressed={status === value} onClick={() => go({ status: value })}>{text}</button>
        ))}
      </div>
      <Problem error={error} />
      {data?.total === 0 && <p className="empty">{status ? 'No files here.' : 'No files yet. Choose some above.'}</p>}
      {data?.total > 0 && (
        <div className="scroll">
          <table>
            <thead><tr><th>File</th><th className="number">Pages</th><th>Uploaded</th><th>Result</th></tr></thead>
            <tbody>
              {data.items.map((doc) => (
                <tr key={doc.id}>
                  <td><Link to={`/files/${doc.id}`}>{doc.file_name}</Link></td>
                  <td className="number">{doc.page_count ?? '–'}</td>
                  <td className="nowrap">{moment(doc.created_at)}</td>
                  <td>{isBusy(doc) ? <Progress doc={doc} /> : <Status doc={doc} />}</td>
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
