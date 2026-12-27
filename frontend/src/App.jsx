import { useEffect, useState } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'

import { api, useApi } from './api.js'
import Compare from './pages/Compare.jsx'
import File from './pages/File.jsx'
import Files from './pages/Files.jsx'
import Invoices from './pages/Invoices.jsx'
import Login from './pages/Login.jsx'
import Overview from './pages/Overview.jsx'
import Review from './pages/Review.jsx'
import { Problem } from './parts.jsx'

export default function App() {
  const [user, setUser] = useState(undefined) // undefined = not known yet, null = logged out
  const [error, setError] = useState(null)

  useEffect(() => {
    api('/auth/me').then(setUser, (problem) => (problem.status === 401 ? setUser(null) : setError(problem)))
    const logout = () => setUser(null)
    window.addEventListener('logged-out', logout)
    return () => window.removeEventListener('logged-out', logout)
  }, [])

  if (error) return <main className="alone"><Problem error={error} /><button onClick={() => location.reload()}>Try again</button></main>
  if (user === undefined) return null
  if (user === null) return <Login onLogin={setUser} />
  return <Book user={user} onLogout={() => setUser(null)} />
}

function Book({ user, onLogout }) {
  const { pathname } = useLocation()
  const { data: stats, error, reload } = useApi('/stats') // also used by the number on the tab
  useEffect(() => {
    reload() // keeps the number on the tab right after moving to another page
    window.scrollTo(0, 0)
  }, [pathname, reload])

  async function logout() {
    await api('/auth/logout', { method: 'POST' }).catch(() => {})
    onLogout()
  }

  return (
    <div className="book">
      <header className="spine">
        <Link to="/" className="name">Invoice AI</Link>
        <nav aria-label="Pages">
          <NavLink to="/" end>Overview</NavLink>
          <NavLink to="/files">Files</NavLink>
          <NavLink to="/invoices">
            Invoices {stats?.needs_review > 0 && <span className="count" title="Waiting for review">{stats.needs_review}</span>}
          </NavLink>
          <NavLink to="/compare">Compare</NavLink>
        </nav>
        <div className="who">
          <span title={user.email}>{user.email}</span>
          <button className="quiet" onClick={logout}>Log out</button>
        </div>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Overview stats={stats} error={error} onChange={reload} />} />
          <Route path="/files" element={<Files onChange={reload} />} />
          <Route path="/files/:id" element={<File />} />
          <Route path="/invoices" element={<Invoices />} />
          <Route path="/invoices/:id" element={<Review onChange={reload} />} />
          <Route path="/compare" element={<Compare />} />
          <Route path="*" element={<><h1>This page does not exist</h1><p><Link to="/">Go to the overview</Link></p></>} />
        </Routes>
      </main>
    </div>
  )
}
