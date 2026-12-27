// Everything that talks to the backend.
import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

function readable(detail) {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map((d) => `${label(d.loc.filter((p) => p !== 'body').join(' '))}: ${d.msg}`).join('. ')
  }
  return 'Something went wrong. Try again.'
}

export async function api(path, { method = 'GET', json, form } = {}) {
  let response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: json ? { 'Content-Type': 'application/json' } : undefined,
      body: json ? JSON.stringify(json) : form,
    })
  } catch {
    throw new ApiError(0, 'The server is not reachable. Is Docker running?')
  }
  const body = response.status === 204 ? null : await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('logged-out'))
    throw new ApiError(response.status, readable(body?.detail))
  }
  return body
}

// Loads data and gives { data, error, reload }. With `again`, loads every 1.5 s while again(data) is true.
export function useApi(path, again) {
  const [state, setState] = useState({ path: null, data: null, error: null })
  const latest = useRef(0)
  const check = useRef(again)
  check.current = again

  const reload = useCallback(async () => {
    if (!path) return
    const number = ++latest.current
    try {
      const data = await api(path)
      if (number === latest.current) setState({ path, data, error: null })
    } catch (error) {
      if (number === latest.current) setState((old) => ({ path, data: old.path === path ? old.data : null, error }))
    }
  }, [path])

  useEffect(() => {
    reload()
    return () => void latest.current++ // ignore an answer that comes after leaving the page
  }, [reload])

  useEffect(() => {
    if (!state.data || !check.current?.(state.data)) return
    const timer = setTimeout(reload, 1500)
    return () => clearTimeout(timer)
  }, [state, reload])

  const current = state.path === path
  return { data: current ? state.data : null, error: current ? state.error : null, reload }
}

const MAX_FILES = 50

export async function uploadFiles(files) {
  const results = []
  for (let start = 0; start < files.length; start += MAX_FILES) {
    const form = new FormData()
    files.slice(start, start + MAX_FILES).forEach((file) => form.append('files', file))
    results.push(...(await api('/documents', { method: 'POST', form })))
  }
  return results
}

// Calls `action` when a file in the list has finished
export function useFinished(list, action) {
  const open = list?.items.filter(isBusy).length
  const before = useRef(open)
  const latest = useRef(action)
  latest.current = action
  useEffect(() => {
    if (before.current !== undefined && open !== undefined && open !== before.current) latest.current()
    before.current = open
  }, [open])
}

export const isBusy = (doc) => doc.status === 'queued' || doc.status === 'processing'

// --- Showing values -----------------------------------------------------------

export function label(name) {
  const text = name.replaceAll('_', ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

// Works on the text, so big amounts lose nothing: "1234567.50" -> "1,234,567.50"
export function money(value) {
  if (value === null || value === undefined || value === '') return '–'
  const [whole, cents = ''] = String(value).split('.')
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + cents.padEnd(2, '0')
}

export function amountText(value) {
  // "10.0000" -> "10", "12.5000" -> "12.5"
  return value === null || value === undefined ? '' : String(value).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '')
}

export function day(value) {
  if (!value) return '–'
  return new Date(`${value}T00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

export function moment(value) {
  return new Date(value).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function plural(count, one, many = `${one}s`) {
  return `${count.toLocaleString('en-US')} ${count === 1 ? one : many}`
}
