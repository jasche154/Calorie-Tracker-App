import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import Evidence from './Evidence'

const SCREENING = 'Screened means each paper was checked by rule; it does not mean the app has read the paper.'
const CREDIT = 'Citations from PubMed, U.S. National Library of Medicine'
const EMPTY_STATUS = {
  last_refreshed_at: null, last_attempt_at: null, last_attempt_status: null, failing_topics: [], capped_topics: [],
  papers: 0,
  topics: [{ topic: 'protein_intake', papers: 0 }, { topic: 'fibre', papers: 0 }],
  turned_away: { total: 0, reasons: [] }, screening: SCREENING, credit: CREDIT,
}
const FULL_STATUS = {
  ...EMPTY_STATUS, last_refreshed_at: '2026-12-09T10:00:00Z', last_attempt_at: '2026-12-09T09:58:00Z',
  last_attempt_status: 'ok', papers: 21,
  topics: [{ topic: 'protein_intake', papers: 20 }, { topic: 'fibre', papers: 1 }, { topic: 'brand_new_topic', papers: 0 }],
  turned_away: { total: 3, reasons: [{ reason: 'preprint', papers: 2 }, { reason: 'some_new_reason', papers: 1 }] },
}
const paper = (n, overrides = {}) => ({
  pmid: String(n), title: `Protein paper ${n}.`, journal: 'Sports medicine', year: 2026, published: '2026-11-20',
  publication_types: ['Meta-Analysis'], doi: null, url: `https://pubmed.ncbi.nlm.nih.gov/${n}/`,
  tier: 'meta_analysis', topics: ['protein_intake'], ...overrides,
})
const FIBRE_PAPER = paper(99, { title: 'Fibre and health.', tier: 'guideline', journal: null, topics: ['fibre'] })

/** Answers like the API: accepted papers for the topic, a page at a time. */
function servePapers(all) {
  return vi.spyOn(api, 'getPapers').mockImplementation(async ({ topic, limit, offset }) => {
    const matching = all.filter((p) => !topic || p.topics.includes(topic))
    return { total: matching.length, limit, offset, papers: matching.slice(offset, offset + limit) }
  })
}

it('explains an empty library honestly: not updated yet, no papers, what the checks do not do', async () => {
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(EMPTY_STATUS)
  servePapers([])
  render(<Evidence />)

  expect(screen.getByRole('heading', { name: 'Where the numbers come from' })).toHaveFocus()
  expect(await screen.findByText('Not updated yet.')).toBeInTheDocument()
  expect(screen.getByText(/0 papers in the library/)).toBeInTheDocument()
  expect(screen.getByText(SCREENING)).toBeInTheDocument()
  expect(screen.getByText(/not a promise that it is right/)).toBeInTheDocument()
  expect(screen.getByText(/nothing on this page is medical advice/)).toBeInTheDocument()
  expect(await screen.findByText(/No papers in the library yet. It fills in by itself/)).toBeInTheDocument()
  expect(screen.queryByRole('link')).not.toBeInTheDocument()
  expect(screen.queryByText(/turned away/)).not.toBeInTheDocument()
  expect(screen.getByText(`${CREDIT}, which does not endorse this app.`)).toBeInTheDocument()
})

it('lists papers with links, when it was last updated, and why others were turned away', async () => {
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  servePapers([...Array.from({ length: 20 }, (_, i) => paper(i + 1)), FIBRE_PAPER])
  render(<Evidence />)

  expect(await screen.findByText(/Last updated \d{1,2} Dec 2026|Last updated Dec \d{1,2}, 2026/)).toBeInTheDocument()
  expect(screen.getByText(/21 papers in the library/)).toBeInTheDocument()
  expect(screen.getByText(/3 papers were turned away/)).toBeInTheDocument()
  expect(screen.getByText('Not yet checked by other scientists (a preprint) (2)')).toBeInTheDocument()
  expect(screen.getByText('some new reason (1)')).toBeInTheDocument() // a reason this version has no wording for

  const link = await screen.findByRole('link', { name: /Protein paper 1\./ })
  expect(link).toHaveAttribute('href', 'https://pubmed.ncbi.nlm.nih.gov/1/')
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noreferrer')
  expect(screen.getAllByText(/Sports medicine · 2026 · Meta-analysis \(combines the results of many studies\)/)).toHaveLength(20)
  expect(screen.getByText('Showing 20 of 21, newest first.')).toBeInTheDocument()
  expect(screen.queryByText(/could not be checked/)).not.toBeInTheDocument()
})

it('says calmly when the last update could not check every topic', async () => {
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue({
    ...FULL_STATUS, last_refreshed_at: '2026-12-05T12:00:00Z', last_attempt_at: '2026-12-11T12:00:00Z', last_attempt_status: 'partial',
    failing_topics: ['fibre'], capped_topics: ['brand_new_topic'], // one not searched, one cut short at the result cap
  })
  servePapers([])
  const { unmount } = render(<Evidence />)
  // "Last updated" is still the last complete update, not the attempt that fell short.
  expect(await screen.findByText(/Last updated (5 Dec|Dec 5,) 2026/)).toBeInTheDocument()
  const note = screen.getByText(/Some topics could not be checked on the last update/)
  expect(note).toHaveTextContent('Some topics could not be checked on the last update (Fiber). The app will try again by itself.')
  expect(screen.getByText('More papers matched than one update reads for: brand new topic. The rest were left out.')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  unmount()

  // Nothing could be reached at all, or only the re-check failed: no topics to name.
  api.getEvidenceStatus.mockResolvedValue({ ...EMPTY_STATUS, last_attempt_at: '2026-12-11T08:00:00Z', last_attempt_status: 'failed' })
  render(<Evidence />)
  expect(await screen.findByText('Not updated yet.')).toBeInTheDocument()
  expect(screen.getByText(/Some topics could not be checked/)).toHaveTextContent('Some topics could not be checked on the last update. The app will try again by itself.')
})

it('does not list a paper twice when a new one arrives between two pages', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  const first = Array.from({ length: 20 }, (_, i) => paper(i + 1))
  vi.spyOn(api, 'getPapers')
    .mockResolvedValueOnce({ total: 21, limit: 20, offset: 0, papers: first })
    // A paper was added at the top meanwhile, so page two starts with the last paper of page one.
    .mockResolvedValueOnce({ total: 22, limit: 20, offset: 20, papers: [first[19], paper(21)] })
  render(<Evidence />)

  await user.click(await screen.findByRole('button', { name: 'Show more' }))

  expect(await screen.findByText('Showing 21 of 22, newest first.')).toBeInTheDocument()
  expect(screen.getAllByRole('link', { name: /Protein paper 20\./ })).toHaveLength(1)
  expect(screen.getByRole('link', { name: /Protein paper 21\./ })).toBeInTheDocument()
  // Everything the server has was asked for (22 rows), so there is nothing more to offer.
  expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument()
})

it('stops offering more when the server has no more to give, whatever the total said', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  vi.spyOn(api, 'getPapers')
    .mockResolvedValueOnce({ total: 25, limit: 20, offset: 0, papers: Array.from({ length: 20 }, (_, i) => paper(i + 1)) })
    .mockResolvedValueOnce({ total: 20, limit: 20, offset: 20, papers: [] })
  render(<Evidence />)
  await user.click(await screen.findByRole('button', { name: 'Show more' }))
  expect(await screen.findByText('Showing 20 of 20, newest first.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument()
})

it('ignores a slow "Show more" that answers after the reader has moved to another topic', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  const protein = Array.from({ length: 21 }, (_, i) => paper(i + 1))
  const fibre = Array.from({ length: 21 }, (_, i) => paper(100 + i, { title: `Fibre paper ${i + 1}.`, topics: ['fibre'] }))
  let answerSlowPage
  vi.spyOn(api, 'getPapers').mockImplementation(({ topic, offset }) => {
    const all = topic === 'fibre' ? fibre : protein
    const page = { total: all.length, limit: 20, offset, papers: all.slice(offset, offset + 20) }
    // Only the second page of the first topic is slow.
    return topic === '' && offset === 20 ? new Promise((resolve) => { answerSlowPage = () => resolve(page) }) : Promise.resolve(page)
  })
  render(<Evidence />)

  await user.click(await screen.findByRole('button', { name: 'Show more' }))
  await user.selectOptions(screen.getByLabelText('Topic'), 'Fiber (1)')
  expect(await screen.findByText('Showing 20 of 21, newest first.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Fibre paper 1\./ })).toBeInTheDocument()
  // The other topic's request is still out, but this topic's own button works.
  expect(screen.getByRole('button', { name: 'Show more' })).toBeEnabled()

  await act(async () => answerSlowPage())

  expect(screen.getByText('Showing 20 of 21, newest first.')).toBeInTheDocument()
  expect(screen.getAllByRole('link')).toHaveLength(20)
  expect(screen.queryByRole('link', { name: /Protein paper/ })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  expect(await screen.findByRole('link', { name: /Fibre paper 21\./ })).toBeInTheDocument()
})

it('shows more papers on request and filters by topic with a labelled control', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  servePapers([...Array.from({ length: 20 }, (_, i) => paper(i + 1)), FIBRE_PAPER])
  render(<Evidence />)

  await user.click(await screen.findByRole('button', { name: 'Show more' }))
  expect(await screen.findByText('Showing 21 of 21, newest first.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument()
  expect(api.getPapers).toHaveBeenLastCalledWith({ topic: '', limit: 20, offset: 20 })

  const topic = screen.getByLabelText('Topic')
  expect(within(topic).getByRole('option', { name: 'Protein (20)' })).toBeInTheDocument()
  expect(within(topic).getByRole('option', { name: 'brand new topic (0)' })).toBeInTheDocument()
  await user.selectOptions(topic, 'Fiber (1)')
  expect(await screen.findByText('Showing 1 of 1, newest first.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: /Fibre and health\./ })).toBeInTheDocument()
  expect(screen.getByText('2026 · Guideline from an expert body')).toBeInTheDocument() // no journal on record: left out
  expect(screen.queryByRole('link', { name: /Protein paper/ })).not.toBeInTheDocument()

  await user.selectOptions(topic, 'brand new topic (0)')
  expect(await screen.findByText('No papers on this topic yet.')).toBeInTheDocument()
})

it('says so when the library or its papers cannot be loaded', async () => {
  vi.spyOn(api, 'getEvidenceStatus').mockRejectedValue(new Error('Failed to fetch'))
  const { unmount } = render(<Evidence />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The library could not be loaded: Failed to fetch')
  unmount()

  api.getEvidenceStatus.mockResolvedValue(FULL_STATUS)
  vi.spyOn(api, 'getPapers').mockRejectedValue(new Error('Failed to fetch'))
  render(<Evidence />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The papers could not be loaded: Failed to fetch')
})

it('does not skip papers when a slow page answers after the list was left, reloaded and paged again', async () => {
  const user = userEvent.setup()
  vi.spyOn(api, 'getEvidenceStatus').mockResolvedValue(FULL_STATUS)
  const everything = Array.from({ length: 60 }, (_, i) => paper(i + 1))
  const fibre = Array.from({ length: 21 }, (_, i) => paper(100 + i, { title: `Fibre paper ${i + 1}.`, topics: ['fibre'] }))
  let answerSlowPage
  vi.spyOn(api, 'getPapers').mockImplementation(({ topic, offset }) => {
    const all = topic === 'fibre' ? fibre : everything
    const page = { total: all.length, limit: 20, offset, papers: all.slice(offset, offset + 20) }
    // Only the very first "Show more" is slow.
    if (topic === '' && offset === 20 && !answerSlowPage) return new Promise((resolve) => { answerSlowPage = () => resolve(page) })
    return Promise.resolve(page)
  })
  render(<Evidence />)
  const topic = await screen.findByLabelText('Topic')

  await user.click(await screen.findByRole('button', { name: 'Show more' })) // still out when we leave
  await user.selectOptions(topic, 'Fiber (1)')
  await screen.findByText('Showing 20 of 21, newest first.')
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  await screen.findByText('Showing 21 of 21, newest first.')
  await user.selectOptions(topic, 'All topics')
  await screen.findByText('Showing 20 of 60, newest first.')
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  await screen.findByText('Showing 40 of 60, newest first.')

  await act(async () => answerSlowPage()) // rows 21-40 again, for a list that already has them

  expect(screen.getByText('Showing 40 of 60, newest first.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  expect(api.getPapers).toHaveBeenLastCalledWith({ topic: '', limit: 20, offset: 40 })
  expect(await screen.findByText('Showing 60 of 60, newest first.')).toBeInTheDocument()
  expect(screen.getAllByRole('link')).toHaveLength(60)
})
