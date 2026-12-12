import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import Evidence from './Evidence'

const SCREENING = 'Screened means each paper was checked by rule; it does not mean the app has read the paper.'
const CREDIT = 'Citations from PubMed, U.S. National Library of Medicine'
const EMPTY_STATUS = {
  last_refreshed_at: null, papers: 0,
  topics: [{ topic: 'protein_intake', papers: 0 }, { topic: 'fibre', papers: 0 }],
  turned_away: { total: 0, reasons: [] }, screening: SCREENING, credit: CREDIT,
}
const FULL_STATUS = {
  ...EMPTY_STATUS, last_refreshed_at: '2026-12-09T10:00:00Z', papers: 21,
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
