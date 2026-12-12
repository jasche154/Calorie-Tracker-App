import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it, vi } from 'vitest'
import { api } from '../api'
import PhotoReader from './PhotoReader'

const NOTICE = 'AI-generated, check before you log.'
const PHOTO = new File(['pixels'], 'photo.jpg', { type: 'image/jpeg' })
const LABEL_PICKER = 'Read a nutrition label: choose a photo'
const MEAL_PICKER = 'Photo of a meal: choose a photo'
const DRAFT = {
  name: 'Granola', brand: null, calories: 418.2, protein: 9.1, carbs: 60, fat: 16.4, fiber: 7.3,
  serving_g: 55, serving_label: '2/3 cup (55g)',
}
const YOGURT = { id: 7, name: 'Greek Yogurt', brand: 'Fage', calories: 97, protein: 9, carbs: 3.9, fat: 5, source: 'openfoodfacts' }
const LIGHT = { ...YOGURT, id: 8, name: 'Greek Yogurt 0%', brand: 'Chobani', calories: 59 }
const MEAL = {
  kind: 'food', notice: 'AI-generated, check before you log',
  items: [
    { name: 'greek yogurt', grams: 150, candidates: [YOGURT, LIGHT] },
    { name: 'durian mousse', grams: 80, candidates: [] },
  ],
}

function renderReader(props = {}) {
  const handlers = { onAdd: vi.fn().mockResolvedValue(undefined), onDraft: vi.fn(), onUnavailable: vi.fn() }
  const { unmount } = render(<PhotoReader dayName="today's log" {...handlers} {...props} />)
  return { user: userEvent.setup(), unmount, ...handlers }
}

it('offers both kinds of photo, from the camera or the gallery, with the AI notice always visible', () => {
  renderReader()
  expect(screen.getByRole('button', { name: 'Read a nutrition label' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Photo of a meal' })).toBeInTheDocument()
  for (const picker of [screen.getByLabelText(LABEL_PICKER), screen.getByLabelText(MEAL_PICKER)]) {
    expect(picker).toHaveAttribute('type', 'file')
    expect(picker).toHaveAttribute('accept', 'image/*')
    expect(picker).not.toHaveAttribute('capture') // with it, Android opens the camera and hides the gallery
  }
  expect(screen.getByText(NOTICE)).toBeInTheDocument()
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
})

it('opens the picker from the button, so it works from the keyboard', async () => {
  const { user } = renderReader()
  const opened = vi.spyOn(screen.getByLabelText(MEAL_PICKER), 'click')
  screen.getByRole('button', { name: 'Photo of a meal' }).focus()
  await user.keyboard('{Enter}')
  expect(opened).toHaveBeenCalledOnce()
})

it('hands a label over as a draft to check, and saves nothing itself', async () => {
  vi.spyOn(api, 'readPhoto').mockResolvedValue({ kind: 'label', draft: DRAFT, notice: '' })
  vi.spyOn(api, 'createFood')
  vi.spyOn(api, 'addLog')
  const { user, onDraft, onAdd } = renderReader()

  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)

  await vi.waitFor(() => expect(onDraft).toHaveBeenCalledExactlyOnceWith(DRAFT))
  expect(api.readPhoto).toHaveBeenCalledExactlyOnceWith('label', PHOTO)
  // The draft is the parent's to show; the reader goes back to rest.
  expect(screen.getByRole('status')).toBeEmptyDOMElement()
  expect(screen.getByRole('button', { name: 'Read a nutrition label' })).toHaveAttribute('aria-disabled', 'false')
  expect(api.createFood).not.toHaveBeenCalled()
  expect(api.addLog).not.toHaveBeenCalled()
  expect(onAdd).not.toHaveBeenCalled()
  expect(screen.getByText(NOTICE)).toBeInTheDocument()
})

it('lists the foods of a meal with the estimate filled in, and logs only the rows the person adds', async () => {
  vi.spyOn(api, 'readPhoto').mockResolvedValue(MEAL)
  const { user, onAdd, onDraft } = renderReader()

  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)

  // Each food row has a status of its own; this is the reader's.
  expect(await screen.findByText('Found 2 foods. Check each one, then add it.')).toHaveAttribute('role', 'status')
  expect(api.readPhoto).toHaveBeenCalledExactlyOnceWith('food', PHOTO)
  expect(onAdd).not.toHaveBeenCalled() // nothing is logged by reading
  expect(onDraft).not.toHaveBeenCalled()

  // The first match is chosen, with the food database's numbers and the estimated amount to edit.
  const picker = screen.getByLabelText('Closest match for greek yogurt')
  expect(within(picker).getAllByRole('option').map((option) => option.textContent)).toEqual([
    'Greek Yogurt · Fage', 'Greek Yogurt 0% · Chobani',
  ])
  expect(screen.getByText(/97 kcal/)).toBeInTheDocument()
  expect(screen.getByLabelText('Grams of Greek Yogurt')).toHaveValue(150)

  await user.selectOptions(picker, 'Greek Yogurt 0% · Chobani')
  expect(screen.getByText(/59 kcal/)).toBeInTheDocument()
  const grams = screen.getByLabelText('Grams of Greek Yogurt 0%')
  expect(grams).toHaveValue(150)
  await user.clear(grams)
  await user.type(grams, '120')
  await user.click(screen.getByRole('button', { name: 'Add' }))

  expect(onAdd).toHaveBeenCalledExactlyOnceWith(LIGHT, 120)
  expect(await screen.findByText("✓ Added 120 g to today's log")).toBeInTheDocument()

  // A food with no match is still named, with a way forward and nothing to add.
  expect(screen.getByText('durian mousse')).toBeInTheDocument()
  expect(screen.getByText('No match in the food database. Search for it by name instead.')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^Add/ })).toHaveLength(1)
  expect(screen.getByText(NOTICE)).toBeInTheDocument()
})

it('shows the server\'s plain message when the photo cannot be read, and lets the person try again', async () => {
  const unreadable = Object.assign(new Error('Nothing could be read from that photo. Try a sharper, closer photo.'), { status: 422 })
  vi.spyOn(api, 'readPhoto').mockRejectedValueOnce(unreadable).mockResolvedValueOnce(MEAL)
  const { user, onUnavailable } = renderReader()

  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  expect(await screen.findByRole('alert')).toHaveTextContent('Nothing could be read from that photo.')
  expect(onUnavailable).not.toHaveBeenCalled()
  expect(screen.getByRole('button', { name: 'Photo of a meal' })).toHaveAttribute('aria-disabled', 'false')

  // The same photo can be chosen again.
  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  expect(await screen.findByText('greek yogurt')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('sends one photo at a time: while it is being read both buttons are off', async () => {
  vi.spyOn(api, 'readPhoto').mockReturnValue(new Promise(() => {}))
  const { user } = renderReader()
  const opened = vi.spyOn(screen.getByLabelText(MEAL_PICKER), 'click')

  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  expect(screen.getByRole('status')).toHaveTextContent('Reading the photo…')
  for (const name of ['Read a nutrition label', 'Photo of a meal']) {
    expect(screen.getByRole('button', { name })).toHaveAttribute('aria-disabled', 'true')
  }
  await user.click(screen.getByRole('button', { name: 'Photo of a meal' }))
  expect(opened).not.toHaveBeenCalled()
  // Even a photo that gets through the picker anyway is not sent.
  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  expect(api.readPhoto).toHaveBeenCalledOnce()
})

it.each([403, 404])('tells the app when photo reading is no longer available to this person (%i)', async (status) => {
  vi.spyOn(api, 'readPhoto').mockRejectedValue(Object.assign(new Error('Not available'), { status }))
  const { user, onUnavailable } = renderReader()
  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  expect(await screen.findByRole('alert')).toHaveTextContent('Not available')
  expect(onUnavailable).toHaveBeenCalledOnce()
})

it('shows no error of its own when the session has ended: the app puts up the sign-in screen', async () => {
  vi.spyOn(api, 'readPhoto').mockRejectedValue(Object.assign(new Error('Sign in to continue'), { status: 401 }))
  const { user } = renderReader()
  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  await vi.waitFor(() => expect(screen.getByRole('status')).toBeEmptyDOMElement())
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it.each([
  ['an answer', (settle) => settle.resolve(MEAL)],
  ['a failure', (settle) => settle.reject(Object.assign(new Error('That photo could not be read just now.'), { status: 502 }))],
])('ignores %s that arrives after the photo was closed', async (_name, finish) => {
  const settle = {}
  vi.spyOn(api, 'readPhoto').mockReturnValue(new Promise((resolve, reject) => Object.assign(settle, { resolve, reject })))
  const { user, onDraft } = renderReader()
  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  await user.click(screen.getByRole('button', { name: 'Close photo' }))
  // The server is still on that photo and takes one at a time, so the next one waits for it.
  expect(screen.getByRole('status')).toHaveTextContent('Finishing the last photo…')
  expect(screen.getByRole('button', { name: 'Photo of a meal' })).toHaveAttribute('aria-disabled', 'true')

  finish(settle)
  await Promise.resolve()
  await Promise.resolve()

  await vi.waitFor(() => expect(screen.getByRole('status')).toBeEmptyDOMElement())
  expect(screen.queryByText('greek yogurt')).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(onDraft).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: 'Close photo' })).not.toBeInTheDocument()
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Photo of a meal' })).toHaveAttribute('aria-disabled', 'false'))
})

it('does not hand over a label draft that arrives after the photo was closed', async () => {
  let finish
  vi.spyOn(api, 'readPhoto').mockReturnValue(new Promise((resolve) => { finish = resolve }))
  const { user, onDraft } = renderReader()
  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  await user.click(screen.getByRole('button', { name: 'Close photo' }))
  finish({ kind: 'label', draft: DRAFT, notice: '' })
  await Promise.resolve()
  await Promise.resolve()
  expect(onDraft).not.toHaveBeenCalled()
})

it('closes the list of foods when the person is done with it', async () => {
  vi.spyOn(api, 'readPhoto').mockResolvedValue(MEAL)
  const { user } = renderReader()
  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  await screen.findByText('greek yogurt')
  await user.click(screen.getByRole('button', { name: 'Close photo' }))
  expect(screen.queryByText('greek yogurt')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Photo of a meal' })).toBeInTheDocument()
})

it('says the food database could not be reached, not that there is no match, when a lookup failed', async () => {
  vi.spyOn(api, 'readPhoto').mockResolvedValue({
    kind: 'food', notice: '', items: [{ name: 'rice', grams: 150, candidates: [], lookup_failed: true }],
  })
  const { user } = renderReader()
  await user.upload(screen.getByLabelText(MEAL_PICKER), PHOTO)
  expect(await screen.findByText(/The food database could not be reached just now/)).toBeInTheDocument()
  expect(screen.queryByText(/No match in the food database/)).not.toBeInTheDocument()
})

it('does not hand over a label draft that arrives after the person left the page', async () => {
  let finish
  vi.spyOn(api, 'readPhoto').mockReturnValue(new Promise((resolve) => { finish = resolve }))
  const { user, onDraft, unmount } = renderReader()
  await user.upload(screen.getByLabelText(LABEL_PICKER), PHOTO)
  unmount()
  finish({ kind: 'label', draft: DRAFT, notice: '' })
  await Promise.resolve()
  await Promise.resolve()
  expect(onDraft).not.toHaveBeenCalled()
})
