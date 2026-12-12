import { useState } from 'react'
import { api, MAX_QUESTION_CHARS, MIN_QUESTION_CHARS } from '../api'

/**
 * One question to the AI coach, one answer. Only rendered for someone who opted in.
 * Everything lives in this component's state, so leaving the tab clears it: nothing is kept.
 */
export default function AskCoach({ onUnavailable }) {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [error, setError] = useState('')
  const [isAsking, setIsAsking] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    if (isAsking) return
    const asked = question.trim()
    setError('')
    setAnswer('')
    // The browser's own check counts spaces; the server does not.
    if (asked.length < MIN_QUESTION_CHARS) {
      setError(`Write a question of at least ${MIN_QUESTION_CHARS} characters.`)
      return
    }
    setIsAsking(true)
    try {
      setAnswer((await api.askCoach(asked)).answer)
    } catch (err) {
      if (err.status !== 401) setError(err.message)
      // Opted out in another tab, or switched off by the operator: let the app find out and hide this.
      if (err.status === 403 || err.status === 404) onUnavailable?.()
    } finally {
      setIsAsking(false)
    }
  }

  return (
    <section className="card coach" aria-labelledby="coach-heading">
      <h2 id="coach-heading">Ask the coach</h2>
      <form className="search" onSubmit={handleSubmit}>
        <input
          type="text" aria-label="Your question" required minLength={MIN_QUESTION_CHARS} maxLength={MAX_QUESTION_CHARS}
          placeholder="One question about your food or training" value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <button type="submit" disabled={isAsking}>{isAsking ? 'Asking…' : 'Ask'}</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {/* Always mounted: screen readers skip a live region that appears with its text already in it. */}
      <div role="status">{answer && <p className="coach__answer">{answer}</p>}</div>
      <p className="muted small">AI-generated, general information, not medical advice.</p>
    </section>
  )
}
