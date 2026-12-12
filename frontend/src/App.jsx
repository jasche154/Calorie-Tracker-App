import { useCallback, useEffect, useState } from 'react'
import { api, setSignedOutHandler, today } from './api'
import Account from './components/Account'
import AiConsent from './components/AiConsent'
import AskCoach from './components/AskCoach'
import Charts from './components/Charts'
import DailyLog from './components/DailyLog'
import DayNav from './components/DayNav'
import Evidence from './components/Evidence'
import ExerciseRatings from './components/ExerciseRatings'
import FoodSearch from './components/FoodSearch'
import ProfileForm from './components/ProfileForm'
import Recipes from './components/Recipes'
import SignIn from './components/SignIn'
import Targets from './components/Targets'
import Train from './components/Train'
import ThisWeek from './components/ThisWeek'
import TrainingSetup from './components/TrainingSetup'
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
  // What the person uses the app for. null = could not be loaded: nothing is asked and nothing is hidden.
  const [training, setTraining] = useState(null)
  const [skippedTraining, setSkippedTraining] = useState(false)
  // Whether the server offers AI to this person and whether they opted in. null = no: nothing about AI is shown.
  const [ai, setAi] = useState(null)
  const [units, setUnitsState] = useState(loadUnits)
  const [tab, setTab] = useState('today')
  const [log, setLog] = useState(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const [error, setError] = useState('')
  const [targetsWarning, setTargetsWarning] = useState('') // separate from error: a log refresh must not clear it
  const [todayDate, setTodayDate] = useState(today)
  // null = following today. A day the user picked stays put when the calendar day changes.
  const [pickedDate, setPickedDate] = useState(null)
  const date = pickedDate ?? todayDate

  // A tab left open overnight must roll over to the new day, or entries land on yesterday.
  useEffect(() => {
    const syncDate = () => setTodayDate(today())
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

  // Opted out in another tab, or switched off by the operator: ask again, and show nothing about AI if that fails.
  // A failed reload keeps what was known: losing it would also hide the way to turn the coach off.
  const refreshAi = () => api.getAiStatus().then(setAi, () => {})

  // Bumping the key reloads the log (below).
  const refreshLog = useCallback(() => setRefreshKey((k) => k + 1), [])

  const loadProfile = async () => {
    // Both are needed before deciding what sign-up still has to ask. The training choices are
    // optional, so failing to load them never keeps anyone out of the app.
    const [prefs, loaded, aiStatus] = await Promise.allSettled([api.getTrainingPrefs(), api.getProfile(), api.getAiStatus()])
    setTraining(prefs.status === 'fulfilled' ? prefs.value : null)
    // A failed reload keeps what was known: losing it would also hide the way to turn the coach off.
    setAi((known) => (aiStatus.status === 'fulfilled' ? aiStatus.value : known))
    if (loaded.status === 'fulfilled') {
      applyProfile(loaded.value)
      return
    }
    const err = loaded.reason
    // 401: the session ended; the signed-out handler has already put up the sign-in screen.
    if (err.status === 401) return
    if (err.status === 404) setStatus('onboarding')
    else { setError(err.message); setStatus('error') }
  }

  const showSignIn = () => {
    // Everything belonging to the person who was signed in goes, so the next one never sees it.
    setMe(null)
    setProfile(null)
    setTargets(null)
    setTraining(null)
    setSkippedTraining(false)
    setAi(null)
    setLog(null)
    setPickedDate(null)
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
    if (status !== 'ready') return undefined
    // Stepping through days quickly: an answer for a day the user has left must not be shown.
    let isCurrent = true
    api.getLog(date)
      .then((l) => { if (isCurrent) { setLog(l); setError('') } })
      .catch((err) => { if (isCurrent) showError(err) })
    return () => { isCurrent = false }
  }, [status, date, refreshKey])

  // `change` is "saved" or "removed". The charts reload on their own when their tab opens.
  const handleWeightChanged = async (change) => {
    try {
      applyProfile(await api.getProfile())
    } catch (err) {
      setTargetsWarning(`Weigh-in ${change}, but your targets could not be refreshed: ${err.message}`)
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

  // Someone here only for nutrition never sees the training side.
  // Each side of the app is offered unless the person said they are only here for the other.
  const tabs = [
    ['today', 'Today'],
    ...(training?.focus === 'workouts' ? [] : [['recipes', 'Recipes']]),
    ...(training?.focus === 'nutrition' ? [] : [['train', 'Train']]),
    ['progress', 'Progress'], ['profile', 'Targets'], ['account', 'Account'],
  ]
  const asksAboutTraining = training && !training.is_set && !skippedTraining

  return (
    <main className="shell">
      <header className="masthead">
        <h1>Fuel<span>log</span></h1>
        {status === 'ready' && (
          <nav aria-label="Sections" className="tabs">
            {tabs.map(([k, l]) => (
              <button key={k} type="button" aria-pressed={tab === k} onClick={() => setTab(k)}>{l}</button>
            ))}
          </nav>
        )}
      </header>

      {status === 'signed-out' && (
        <SignIn onSignedIn={(account) => { setMe(account); setAi(null); setStatus('loading'); loadProfile() }} />
      )}

      {status === 'onboarding' && (asksAboutTraining
        ? <TrainingSetup prefs={training} isOnboarding onSaved={setTraining} onSkip={() => setSkippedTraining(true)} />
        : <ProfileForm profile={null} me={me} units={units} setUnits={setUnits} onSaved={applyProfile} />
      )}

      {status === 'ready' && tab === 'today' && (
        <div className="today">
          <div className="today__main">
            <DayNav date={date} today={todayDate} onChange={(d) => setPickedDate(d === todayDate ? null : d)} />
            {/* Only the log of the day on screen: while another day loads, or fails to, the old
                one must not sit there looking like it. */}
            {log && log.date === date && <DailyLog log={log} today={todayDate} targets={targets} onChanged={refreshLog} />}
            <FoodSearch
              date={date} today={todayDate} onLogged={refreshLog}
              canReadPhotos={Boolean(ai?.available && ai.opted_in)} onAiUnavailable={refreshAi}
            />
          </div>
          <aside className="today__side">
            <WeightLog units={units} onChanged={handleWeightChanged} />
            <Targets targets={targets} units={units} />
          </aside>
        </div>
      )}

      {status === 'ready' && tab === 'train' && <Train units={units} />}
      {status === 'ready' && tab === 'recipes' && <Recipes today={todayDate} onLogged={refreshLog} />}

      {status === 'ready' && tab === 'progress' && (
        <>
          <ThisWeek units={units} refreshKey={refreshKey} />
          {/* Mounted only on this tab, so a question and its answer are gone once the tab is left. */}
          {ai?.available && ai.opted_in && <AskCoach onUnavailable={refreshAi} />}
          <Charts units={units} refreshKey={refreshKey} />
        </>
      )}

      {status === 'ready' && tab === 'profile' && (
        <ProfileForm
          key={profile.id + profile.weight_kg}
          profile={profile} me={me} units={units} setUnits={setUnits}
          onSaved={(data) => { applyProfile(data); setTab('today') }}
        />
      )}
      {status === 'ready' && tab === 'account' && (
        <>
          <Account me={me} onSignedOut={showSignIn} />
          {ai?.available && <AiConsent status={ai} onChanged={setAi} />}
          {/* Without the saved choices the form would show defaults, and saving it would overwrite them. */}
          {training
            ? <TrainingSetup prefs={training} onSaved={setTraining} />
            : <p className="muted">Your training settings could not be loaded. Reload the page to try again.</p>}
          <ExerciseRatings />
        </>
      )}
      {/* Not a main tab: most people never open it. The link is in the footer. */}
      {status === 'ready' && tab === 'evidence' && <Evidence />}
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
        {status === 'ready' && (
          <p>
            <button type="button" className="link" onClick={() => setTab('evidence')}>
              Where the numbers come from: the research library
            </button>
          </p>
        )}
      </footer>
    </main>
  )
}
