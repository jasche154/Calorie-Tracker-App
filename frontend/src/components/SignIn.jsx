import { useState } from 'react'
import { api, today } from '../api'

const MIN_AGE = 13
const BLOCKED_KEY = 'calorie-tracker-signup-closed'

function ageOn(birthDate, onDate) {
  const [by, bm, bd] = birthDate.split('-').map(Number)
  const [ty, tm, td] = onDate.split('-').map(Number)
  return ty - by - (tm < bm || (tm === bm && td < bd) ? 1 : 0)
}

function isSignupClosed() {
  try { return localStorage.getItem(BLOCKED_KEY) === '1' } catch { return false }
}

/** Sign in or create an account with a one-time code sent by email. No passwords. */
export default function SignIn({ onSignedIn }) {
  // choose | birth | email | code | closed
  const [step, setStep] = useState('choose')
  const [isNew, setIsNew] = useState(false)
  const [birthDate, setBirthDate] = useState('')
  const [email, setEmail] = useState('')
  const [consent, setConsent] = useState(false)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const begin = (creating) => {
    setError('')
    setIsNew(creating)
    // Someone already told they are too young does not get to just try another date.
    setStep(creating ? (isSignupClosed() ? 'closed' : 'birth') : 'email')
  }

  function submitBirthDate(e) {
    e.preventDefault()
    if (ageOn(birthDate, today()) < MIN_AGE) {
      // Nothing about them has been sent anywhere at this point, and nothing will be.
      try { localStorage.setItem(BLOCKED_KEY, '1') } catch { /* storage unavailable */ }
      setStep('closed')
      return
    }
    setStep('email')
  }

  async function run(action) {
    setError('')
    setBusy(true)
    try {
      await action()
    } catch (err) {
      if (err.status === 409) {
        // No account for this email: the code is still good, so collect what sign-up needs and reuse it.
        setIsNew(true)
        setNotice('There is no account for that email yet. Tell us a little more to create one.')
        setStep(isSignupClosed() ? 'closed' : 'birth')
      } else if (err.status === 403) {
        // The server's date can differ from this device's on a birthday: remember its answer too.
        try { localStorage.setItem(BLOCKED_KEY, '1') } catch { /* storage unavailable */ }
        setStep('closed')
      } else {
        // A code that failed while finishing sign-up from the email step is of no more use
        // there: forget it, so the same button now sends a fresh one.
        if (err.status === 400 && step !== 'code') setCode('')
        setError(err.message)
      }
    } finally {
      setBusy(false)
    }
  }

  const sendCode = () => run(async () => {
    await api.requestCode(email)
    setNotice(`We sent a 6-digit code to ${email.trim()}. It works once and expires in 10 minutes.`)
    setStep('code')
  })

  const verify = () => run(async () => {
    const details = { email, code }
    onSignedIn(await api.verifyCode(isNew ? { ...details, birth_date: birthDate, consent } : details))
  })

  const submitEmail = (e) => {
    e.preventDefault()
    // Coming back from "no account yet" there is already a working code: do not send another.
    if (isNew && code) verify()
    else sendCode()
  }

  return (
    <div className="card signin">
      {step === 'choose' && (
        <>
          <h2>Welcome</h2>
          <p className="muted">Track what you eat and get targets that fit you. You sign in with a code we email you, so there is no password to remember.</p>
          <div className="actions">
            <button type="button" className="primary" onClick={() => begin(true)}>Create account</button>
            <button type="button" onClick={() => begin(false)}>Sign in</button>
          </div>
        </>
      )}

      {step === 'birth' && (
        <form onSubmit={submitBirthDate}>
          <h2>When were you born?</h2>
          {notice && <p className="muted" role="status">{notice}</p>}
          <label>Date of birth
            <input type="date" required autoFocus min="1900-01-01" max={today()} value={birthDate} onChange={(e) => setBirthDate(e.target.value)} />
          </label>
          <div className="actions">
            <button type="submit">Continue</button>
            <button type="button" className="ghost" onClick={() => setStep('choose')}>Back</button>
          </div>
        </form>
      )}

      {step === 'closed' && (
        <>
          <h2>Sorry, you can't use this app.</h2>
          <button type="button" className="ghost" onClick={() => setStep('choose')}>Back</button>
        </>
      )}

      {step === 'email' && (
        <form onSubmit={submitEmail}>
          <h2>{isNew ? 'Create your account' : 'Sign in'}</h2>
          <label>Email
            <input
              type="email" required autoFocus autoComplete="email" value={email}
              // A code belongs to the address it was sent to.
              onChange={(e) => { setEmail(e.target.value); setCode('') }}
            />
          </label>
          {isNew && (
            <label className="check">
              <input type="checkbox" required checked={consent} onChange={(e) => setConsent(e.target.checked)} />
              <span>
                I agree to this app storing the weight, food and goals I enter, so it can work out my targets
                and suggestions. It is not shared with or sold to anyone, and I can export or delete it at any time.
              </span>
            </label>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          <div className="actions">
            <button type="submit" disabled={busy}>{isNew && code ? 'Create account' : 'Email me a code'}</button>
            <button type="button" className="ghost" onClick={() => setStep('choose')}>Back</button>
          </div>
        </form>
      )}

      {step === 'code' && (
        <form onSubmit={(e) => { e.preventDefault(); verify() }}>
          <h2>Enter your code</h2>
          <p className="muted" role="status">{notice}</p>
          <label>6-digit code
            <input
              required autoFocus inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6}
              value={code} onChange={(e) => setCode(e.target.value.trim())}
            />
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <div className="actions">
            <button type="submit" disabled={busy}>{isNew ? 'Create account' : 'Sign in'}</button>
            <button type="button" className="ghost" disabled={busy} onClick={sendCode}>Send a new code</button>
            <button type="button" className="ghost" disabled={busy} onClick={() => { setCode(''); setError(''); setNotice(''); setStep('email') }}>
              Use a different email
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
