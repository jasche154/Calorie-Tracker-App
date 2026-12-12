import { useState } from 'react'
import { api } from '../api'

/**
 * The opt-in for the AI coach. Only rendered where the server offers AI to this person
 * (the operator switched it on, and the person is an adult). Off until they say yes to
 * the disclosure, which comes from the server so that what is agreed to is what is sent.
 */
export default function AiConsent({ status, onChanged }) {
  const [hasAgreed, setHasAgreed] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const change = (action) => async () => {
    setError('')
    setBusy(true)
    try {
      onChanged(await action())
      setHasAgreed(false)
    } catch (err) {
      if (err.status !== 401) setError(err.message)
      if (err.status === 409) {
        // The wording changed since this page loaded: show the new one, to be read and ticked again.
        setHasAgreed(false)
        api.getAiStatus().then(onChanged, () => setError('The new text could not be loaded. Reload the page, then try again.'))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="ai-heading">
      <h2 id="ai-heading">AI coach</h2>
      {error && <p className="error" role="alert">{error}</p>}
      {status.opted_in ? (
        <>
          <p>
            On. You can ask the coach one question at a time on the Progress tab, and have a photo of a meal or a
            nutrition label read on the Today tab.
          </p>
          <p className="muted small">{status.disclosure}</p>
          <button type="button" disabled={busy} onClick={change(api.aiOptOut)}>Turn the AI coach off</button>
        </>
      ) : (
        <>
          <p>
            Off. The app works fully without it. Turned on, you can ask one question at a time and get a short answer
            written by an AI model: general information, not medical advice. You can also have it read a photo of a
            meal or a nutrition label, for you to check before anything is logged.
          </p>
          <label className="check">
            <input type="checkbox" checked={hasAgreed} onChange={(e) => setHasAgreed(e.target.checked)} />
            <span>{status.disclosure}</span>
          </label>
          <div className="actions">
            <button type="button" disabled={!hasAgreed || busy} onClick={change(() => api.aiOptIn(status.disclosure))}>Turn the AI coach on</button>
          </div>
          <p className="muted small">You can turn it off again here at any time.</p>
        </>
      )}
    </section>
  )
}
