import { useCallback, useEffect, useState } from 'react'
import { api, setSignedOutHandler, today } from './api'
import Account from './components/Account'
import Charts from './components/Charts'
import DailyLog from './components/DailyLog'
import FoodSearch from './components/FoodSearch'
import ProfileForm from './components/ProfileForm'
import SignIn from './components/SignIn'
import Targets from './components/Targets'
import WeightLog from './components/WeightLog'
import './App.css'

const UNITS_KEY = 'calorie-tracker-units'
const DATE_CHECK_MS = 60_000

function loadUnits() {
  try {
    return localStorage.getItem(UNITS_KEY) || 'imperial'
  } catch {
    return 'imperial'
  }
}

export default function App() {
  const [status, setStatus] = useState('loading') // loading | signed-out | onboarding | ready | error
  const [me, setMe] = useState(null)
  const [profile, setProfile] = useState(null)
  const [targets, setTargets] = useState(null)
  const [units, setUnitsState] = useState(loadUnits)
  const [tab, setTab] = useState('today')
  const [log, setLog] = useState(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const [error, setError] = useState('')
  const [targetsWarning, setTargetsWarning] = useState('') // separate from error: a log refresh must not clear it
  const [date, setDate] = useState(today)

  // A tab left open overnight must roll over to the new day, or entries land on yesterday.
  useEffect(() => {
    const syncDate = () => setDate(today())
    const timer = setInterval(syncDate, DATE_CHECK_MS)
    document.addEventListener('visibilitychange', syncDate)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', syncDate)
    }
  }, [])

  const setUnits = (u) => {
    setUnitsState(u)
    try { localStorage.setItem(UNITS_KEY, u) } catch { /* storage unavailable: keep in memory */ }
  }

  const applyProfile = ({ profile: p, targets: t }) => {
    setProfile(p)
    setTargets(t)
    setTargetsWarning('')
    setStatus('ready')
  }

  // A 401 is not an error to show: the session ended, and the sign-in screen is already up.
  // Keeping its message would greet the next person to sign in with "Sign in to continue".
  const showError = (err) => { if (err.status !== 401) setError(err.message) }

  const refreshLog = useCallback(() => {
    api.getLog(date).then((l) => { setLog(l); setError('') }).catch(showError)
    setRefreshKey((k) => k + 1)
  }, [date])

  const loadProfile = () => {
    api.getProfile()
      .then(applyProfile)
      .catch((err) => {
        // 401: the session ended; the signed-out handler has already put up the sign-in screen.
        if (err.status === 401) return
        if (err.status === 404) setStatus('onboarding')
        else { setError(err.message); setStatus('error') }
      })
  }

  const showSignIn = () => {
    // Everything belonging to the person who was signed in goes, so the next one never sees it.
    setMe(null)
    setProfile(null)
    setTargets(null)
    setLog(null)
    setError('')
    setTargetsWarning('')
    setTab('today')
    setStatus('signed-out')
  }

  const loadSession = () => {
    api.me()
      .then((account) => { setMe(account); loadProfile() })
      .catch((err) => {
        if (err.status === 401) showSignIn()
        else { setError(err.message); setStatus('error') }
      })
  }
  useEffect(() => {
    // A session that ends while the app is open (expired, signed out elsewhere) lands here too.
    setSignedOutHandler(showSignIn)
    loadSession()
  }, [])

  useEffect(() => {
    if (status === 'ready') api.getLog(date).then(setLog).catch(showError)
  }, [status, date])

  const handleWeightLogged = async () => {
    setRefreshKey((k) => k + 1)
    try {
      applyProfile(await api.getProfile())
    } catch (err) {
      setTargetsWarning(`Weigh-in saved, but your targets could not be refreshed: ${err.message}`)
    }
  }

  if (status === 'loading') return <main className="shell"><p className="muted">Loading…</p></main>
  if (status === 'error') {
    return (
      <main className="shell">
        <p className="error" role="alert">Can't reach the app's server right now.</p>
        <p className="muted">Your data is safe. Make sure the server is running, then try again.</p>
        <button type="button" onClick={() => { setError(''); setStatus('loading'); loadSession() }}>Try again</button>
        <p className="muted small">Details: {error}</p>
      </main>
    )
  }

  return (
    <main className="shell">
      <header className="masthead">
        <h1>Fuel<span>log</span></h1>
        {status === 'ready' && (
          <nav aria-label="Sections" className="tabs">
            {[['today', 'Today'], ['progress', 'Progress'], ['profile', 'Targets'], ['account', 'Account']].map(([k, l]) => (
              <button key={k} type="button" aria-pressed={tab === k} onClick={() => setTab(k)}>{l}</button>
            ))}
          </nav>
        )}
      </header>

      {status === 'signed-out' && (
        <SignIn onSignedIn={(account) => { setMe(account); setStatus('loading'); loadProfile() }} />
      )}

      {status === 'onboarding' && (
        <ProfileForm profile={null} me={me} units={units} setUnits={setUnits} onSaved={applyProfile} />
      )}

      {status === 'ready' && tab === 'today' && (
        <div className="today">
          <div className="today__main">
            {log && <DailyLog log={log} targets={targets} onChanged={refreshLog} />}
            <FoodSearch date={date} onLogged={refreshLog} />
          </div>
          <aside className="today__side">
            <WeightLog units={units} onLogged={handleWeightLogged} />
            <Targets targets={targets} units={units} />
          </aside>
        </div>
      )}

      {status === 'ready' && tab === 'progress' && <Charts units={units} refreshKey={refreshKey} />}

      {status === 'ready' && tab === 'profile' && (
        <ProfileForm
          key={profile.id + profile.weight_kg}
          profile={profile} me={me} units={units} setUnits={setUnits}
          onSaved={(data) => { applyProfile(data); setTab('today') }}
        />
      )}
      {status === 'ready' && tab === 'account' && <Account me={me} onSignedOut={showSignIn} />}
      {error && status === 'ready' && <p className="error" role="alert">{error}</p>}
      {targetsWarning && status === 'ready' && <p className="error" role="alert">{targetsWarning}</p>}
      <footer className="fineprint">
        <p>
          General information for healthy people, not medical advice. Talk to a doctor before changing your diet or
          training, especially if you are under 18, pregnant, or have a health condition or a history of disordered eating.
        </p>
        <p>
          Food data from <a href="https://world.openfoodfacts.org" target="_blank" rel="noreferrer">Open Food Facts</a>,
          available under the <a href="https://opendatacommons.org/licenses/odbl/1-0/" target="_blank" rel="noreferrer">Open Database License</a>.
        </p>
      </footer>
    </main>
  )
}
