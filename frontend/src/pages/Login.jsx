import { useState } from 'react'

import { api } from '../api.js'
import { Circled, Problem, Tick } from '../parts.jsx'

export default function Login({ onLogin }) {
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)

  async function submit(event) {
    event.preventDefault()
    const form = new FormData(event.target)
    setBusy(true)
    setError(null)
    try {
      onLogin(await api('/auth/login', { method: 'POST', json: Object.fromEntries(form) }))
    } catch (problem) {
      setError(problem)
      setBusy(false)
    }
  }

  return (
    <main className="login">
      <section className="example" aria-label="Example of a checked invoice">
        <p className="name">Invoice AI</p>
        <h1>Reads the invoice. Then checks the sum.</h1>
        <dl className="sum">
          <div><dt>Subtotal</dt><dd>20,440.00 <Tick /></dd></div>
          <div><dt>VAT 15%</dt><dd>3,066.00 <Tick /></dd></div>
          <div className="result"><dt>Total</dt><dd><Circled>25,506.00</Circled></dd></div>
        </dl>
        <p className="pencil">should be 23,506.00</p>
      </section>
      <form onSubmit={submit}>
        <h2>Log in</h2>
        <label>Email<input name="email" type="email" autoComplete="username" required autoFocus /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        <Problem error={error} />
        <button className="main" disabled={busy}>{busy ? 'Logging in…' : 'Log in'}</button>
      </form>
    </main>
  )
}
