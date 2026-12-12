import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import PaperList from './PaperList'

const PAGE_SIZE = 20
const TOPICS = {
  protein_intake: 'Protein',
  energy_deficit: 'Losing weight',
  energy_surplus: 'Gaining weight',
  dietary_fat: 'Fat in the diet',
  fibre: 'Fiber',
  hydration: 'Water',
  training_volume: 'How much to train',
  training_frequency: 'How often to train',
  training_progression: 'Making training harder over time',
  youth_training: 'Strength training under 18',
  youth_dieting: 'Dieting under 18',
  adherence: 'Sticking with a plan',
}
const REASONS = {
  retracted: 'Withdrawn by the journal (retracted)',
  expression_of_concern: 'The journal has raised concerns about it',
  retraction_or_concern_notice: 'A notice about another paper, not a study',
  preprint: 'Not yet checked by other scientists (a preprint)',
  not_accepted_publication_type: 'Not a guideline or a study that combines other studies',
  animal_or_non_human: 'About animals or lab work, not people',
  no_journal: 'Not published in a journal',
}
const UNFINISHED = ['partial', 'failed'] // a last update that could not check everything
// A topic or reason added on the server still reads sensibly before it gets a label here.
const plain = (labels, key) => labels[key] ?? key.replaceAll('_', ' ')
const day = (iso) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })

function Papers({ topics }) {
  const [topic, setTopic] = useState('')
  const [page, setPage] = useState(null) // { topic, total, papers, fetched: rows received so far }
  const [failure, setFailure] = useState(null) // { topic, message }: shown only under the topic it belongs to
  const [loadingMoreFor, setLoadingMoreFor] = useState(null) // the topic a "Show more" is in flight for

  useEffect(() => {
    let isCurrent = true
    api.getPapers({ topic, limit: PAGE_SIZE, offset: 0 })
      .then((first) => {
        if (!isCurrent) return
        setPage({ topic, total: first.total, papers: first.papers, fetched: first.papers.length })
        setFailure(null)
      })
      .catch((err) => { if (isCurrent) setFailure({ topic, message: err.message }) })
    return () => { isCurrent = false }
  }, [topic])

  const showMore = async () => {
    setLoadingMoreFor(topic)
    try {
      const offset = page.fetched
      const next = await api.getPapers({ topic, limit: PAGE_SIZE, offset })
      setPage((shown) => {
        // An answer for a topic the reader has since left must not touch the list now on screen.
        // Nor one for a list that has moved on (left, come back to and paged again meanwhile):
        // added to it, the count of rows fetched would jump and the next page would skip some.
        if (shown.topic !== topic || shown.fetched !== offset) return shown
        // Pages are cut by position, so a paper added in between pushes one from the last page onto this one.
        const seen = new Set(shown.papers.map((p) => p.pmid))
        const fresh = next.papers.filter((p) => !seen.has(p.pmid))
        // An empty page means there is no more, whatever the total said: stop offering "Show more".
        const fetched = next.papers.length > 0 ? shown.fetched + next.papers.length : next.total
        return { ...shown, total: next.total, papers: [...shown.papers, ...fresh], fetched }
      })
      setFailure((failed) => (failed?.topic === topic ? null : failed))
    } catch (err) {
      setFailure({ topic, message: err.message })
    } finally {
      setLoadingMoreFor((loading) => (loading === topic ? null : loading))
    }
  }

  // While another topic loads, the old topic's papers must not sit under the new topic's name.
  const shown = page?.topic === topic ? page : null
  const error = failure?.topic === topic ? failure.message : ''
  return (
    <>
      <label>
        Topic
        <select value={topic} onChange={(e) => setTopic(e.target.value)}>
          <option value="">All topics</option>
          {topics.map((t) => <option key={t.topic} value={t.topic}>{plain(TOPICS, t.topic)} ({t.papers})</option>)}
        </select>
      </label>
      {error && <p className="error" role="alert">The papers could not be loaded: {error}</p>}
      {!error && !shown && <p className="muted" role="status">Loading papers…</p>}
      {shown && shown.total === 0 && (
        <p className="empty">
          {topic ? 'No papers on this topic yet.' : 'No papers in the library yet. It fills in by itself, about once a week.'}
        </p>
      )}
      {shown && shown.total > 0 && (
        <>
          <p className="muted small" role="status">Showing {shown.papers.length} of {shown.total}, newest first.</p>
          <PaperList papers={shown.papers} />
          {shown.fetched < shown.total && (
            <button type="button" disabled={loadingMoreFor === topic} onClick={showMore}>Show more</button>
          )}
        </>
      )}
    </>
  )
}

/** What the evidence library is, when it was last updated, what screening means, and the papers in it. */
export default function Evidence() {
  const headingRef = useRef(null)
  const [status, setStatus] = useState(null)
  const [error, setError] = useState('')

  // Reached from a link at the bottom of the page: bring the reader to the top of this one.
  useEffect(() => { headingRef.current?.focus() }, [])

  useEffect(() => {
    let isCurrent = true
    api.getEvidenceStatus()
      .then((s) => { if (isCurrent) setStatus(s) })
      .catch((err) => { if (isCurrent) setError(err.message) })
    return () => { isCurrent = false }
  }, [])

  const named = (topics) => topics.map((t) => plain(TOPICS, t)).join(', ')

  return (
    <section className="card evidence" aria-labelledby="evidence-heading">
      <h2 id="evidence-heading" ref={headingRef} tabIndex={-1}>Where the numbers come from</h2>
      <p>
        The targets this app gives you rest on published research. This page shows the library of papers the app
        keeps on those topics. To see the papers behind one of your own numbers, choose Sources under it on the Today page.
      </p>
      <p>
        About once a week the app looks on PubMed, the public index of medical research, for new guidelines and for
        studies that combine the results of many other studies. It adds the ones that pass its checks and takes out
        any that have since been withdrawn.
      </p>
      {error && <p className="error" role="alert">The library could not be loaded: {error}</p>}
      {!error && !status && <p className="muted" role="status">Loading the library…</p>}
      {status && (
        <>
          <p>
            <strong>{status.last_refreshed_at ? `Last updated ${day(status.last_refreshed_at)}.` : 'Not updated yet.'}</strong>{' '}
            {status.papers.toLocaleString()} {status.papers === 1 ? 'paper' : 'papers'} in the library.
          </p>
          {UNFINISHED.includes(status.last_attempt_status) && (
            <p className="muted small">
              Some topics could not be checked on the last update
              {status.failing_topics.length > 0 && ` (${named(status.failing_topics)})`}.
              The app will try again by itself.
            </p>
          )}
          {status.capped_topics.length > 0 && (
            <p className="muted small">
              More papers matched than one update reads for: {named(status.capped_topics)}. The rest were left out.
            </p>
          )}

          <h3>What the checks do, and what they do not</h3>
          <p>{status.screening}</p>
          <p>
            So a paper being listed here is not a promise that it is right. New papers do not change your targets by
            themselves, and nothing on this page is medical advice.
          </p>
          {status.turned_away.total > 0 && (
            <>
              <p>
                {status.turned_away.total.toLocaleString()} {status.turned_away.total === 1 ? 'paper was' : 'papers were'} turned
                away. The most common reasons:
              </p>
              <ul>
                {status.turned_away.reasons.map((r) => <li key={r.reason}>{plain(REASONS, r.reason)} ({r.papers})</li>)}
              </ul>
            </>
          )}

          <h3>Papers in the library</h3>
          <Papers topics={status.topics} />
          <p className="muted small">{status.credit}, which does not endorse this app.</p>
        </>
      )}
    </section>
  )
}
