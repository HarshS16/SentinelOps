import { NavLink, Route, Routes } from 'react-router-dom'
import IncidentsPage from './pages/IncidentsPage'
import IncidentDetailPage from './pages/IncidentDetailPage'

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <span className="logo">SentinelOps</span>
        <nav>
          <NavLink to="/" end>Incidents</NavLink>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<IncidentsPage />} />
          <Route path="/incidents/:id" element={<IncidentDetailPage />} />
        </Routes>
      </main>
    </div>
  )
}
