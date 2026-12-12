import { useState } from 'react'
import { api } from '../api'

const REVOKE_DELAY_MS = 10_000

function download(filename, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  // Some browsers only start the download for a link that is in the page, and cancel it
  // if the URL is revoked straight away.
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), REVOKE_DELAY_MS)
}

/** Who is signed in, and the three things a person can always do with their data. */
export default function Account({ me, onSignedOut }) {
  const [error, setError] = useState('')
  const [isConfirmingDelete, setIsConfirmingDelete] = useState(false)
  const [busy, setBusy] = useState(false)

  const run = (action) => async () => {
    setError('')
    setBusy(true)
    try {
      await action()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" aria-labelledby="account-heading">
      <h2 id="account-heading">Account</h2>
      <p>Signed in as <strong>{me.email}</strong></p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions">
        <button type="button" disabled={busy} onClick={run(async () => { await api.signOut(); onSignedOut() })}>Sign out</button>
        <button type="button" disabled={busy} onClick={run(async () => download('my-data.json', await api.exportAccount()))}>
          Download my data
        </button>
        <button type="button" className="ghost" onClick={() => setIsConfirmingDelete(true)}>Delete my account…</button>
      </div>
      {isConfirmingDelete && (
        <div role="alertdialog" aria-labelledby="delete-heading" className="confirm">
          <h3 id="delete-heading">Delete your account and everything in it?</h3>
          <p>Your profile, food log, weigh-ins and custom foods are removed for good. This cannot be undone.</p>
          <div className="actions">
            <button type="button" className="danger" disabled={busy} onClick={run(async () => { await api.deleteAccount(); onSignedOut() })}>
              Yes, delete everything
            </button>
            <button type="button" className="ghost" autoFocus onClick={() => setIsConfirmingDelete(false)}>Keep my account</button>
          </div>
        </div>
      )}
      <h3>How your data is used</h3>
      <p className="muted small">
        The app keeps your email, date of birth, and the weight, food and goals you enter. It uses them only to work out
        your targets and suggestions. Nothing is sold, shared, or used for advertising.
      </p>
    </section>
  )
}
