import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api'
import FoodSearch from './FoodSearch'

const YOGURT = { id: 7, name: 'Greek Yogurt', brand: 'Fage', calories: 97, protein: 9, carbs: 3.9, fat: 5 }

async function searchFor(user) {
  vi.spyOn(api, 'searchFoods').mockResolvedValue({ query: 'yogurt', source: 'api', results: [YOGURT] })
  await user.type(screen.getByLabelText('Search foods'), 'yogurt')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  return screen.findByRole('button', { name: 'Add' })
}

describe('adding a food from search', () => {
  let user
  let onLogged
  beforeEach(() => {
    user = userEvent.setup()
    onLogged = vi.fn()
    vi.spyOn(api, 'recentFoods').mockResolvedValue([])
    render(<FoodSearch date="2026-12-11" today="2026-12-11" onLogged={onLogged} />)
  })

  it('blocks a second add while the first is in flight, then confirms in the row', async () => {
    let finish
    vi.spyOn(api, 'addLog').mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const add = await searchFor(user)

    await user.click(add)
    const pending = screen.getByRole('button', { name: 'Adding…' })
    expect(pending).toHaveAttribute('aria-disabled', 'true')
    await user.click(pending)
    // Editing the amount mid-request must not re-open the double add.
    await user.type(screen.getByLabelText('Grams of Greek Yogurt'), '5')
    await user.click(screen.getByRole('button', { name: 'Adding…' }))
    expect(api.addLog).toHaveBeenCalledOnce()
    expect(api.addLog).toHaveBeenCalledWith({ date: '2026-12-11', food_id: 7, grams: 100 })

    finish({})
    expect(await screen.findByText("✓ Added 100 g to today's log")).toHaveAttribute('role', 'status')
    expect(onLogged).toHaveBeenCalledOnce()
    // The food just logged belongs in the recent list. The reload starts after the confirmation shows.
    await vi.waitFor(() => expect(api.recentFoods).toHaveBeenCalledTimes(2))
  })

  it('shows a failed add next to the row and does not report success', async () => {
    vi.spyOn(api, 'addLog').mockRejectedValue(new Error('Food not found'))
    await user.click(await searchFor(user))
    expect(await screen.findByRole('alert')).toHaveTextContent('Food not found')
    expect(onLogged).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Add' })).toHaveAttribute('aria-disabled', 'false')
  })

  it('labels every custom-food field', async () => {
    await user.click(screen.getByRole('button', { name: '+ Create custom food' }))
    const labels = [
      'Food name', 'Brand, optional', 'Calories (kcal)', 'Protein (g)', 'Carbs (g)', 'Fat (g)', 'Fiber (g)',
      'Serving size (g), optional', 'Serving name, optional',
    ]
    for (const label of labels) {
      expect(screen.getByLabelText(label)).toBeInTheDocument()
    }
  })
})

const TODAY = '2026-12-11'
const POT = { ...YOGURT, id: 8, name: 'Yogurt pot', serving_g: 150, serving_label: '1 pot (150 g)' }

function renderSearch({ recent = [], date = TODAY } = {}) {
  vi.spyOn(api, 'recentFoods').mockResolvedValue(recent)
  const onLogged = vi.fn()
  render(<FoodSearch date={date} today={TODAY} onLogged={onLogged} />)
  return { user: userEvent.setup(), onLogged }
}

describe('recent foods', () => {
  it('offers the last logged foods above the search box, prefilled with the last amount', async () => {
    const { user, onLogged } = renderSearch({ recent: [{ ...YOGURT, last_grams: 170 }] })
    vi.spyOn(api, 'addLog').mockResolvedValue({})

    const recent = await screen.findByRole('list', { name: 'Recent' })
    expect(recent.compareDocumentPosition(screen.getByLabelText('Search foods')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(recent).getByLabelText('Grams of Greek Yogurt')).toHaveValue(170)

    await user.click(within(recent).getByRole('button', { name: 'Add again' }))
    expect(api.addLog).toHaveBeenCalledWith({ date: TODAY, food_id: 7, grams: 170 })
    expect(await within(recent).findByText("✓ Added 170 g to today's log")).toHaveAttribute('role', 'status')
    expect(onLogged).toHaveBeenCalledOnce()
    // Rows stay where they are after "add again".
    expect(api.recentFoods).toHaveBeenCalledOnce()
  })

  it('shows a failed "add again" next to its row', async () => {
    const { user, onLogged } = renderSearch({ recent: [{ ...YOGURT, last_grams: 170 }] })
    vi.spyOn(api, 'addLog').mockRejectedValue(new Error('Food not found'))
    await user.click(await screen.findByRole('button', { name: 'Add again' }))
    expect(await within(screen.getByRole('list', { name: 'Recent' })).findByRole('alert')).toHaveTextContent('Food not found')
    expect(onLogged).not.toHaveBeenCalled()
  })

  it('has no recent section for someone who has logged nothing, and search still works if it cannot load', async () => {
    vi.spyOn(api, 'recentFoods').mockRejectedValue(new Error('Failed to fetch'))
    render(<FoodSearch date={TODAY} today={TODAY} onLogged={() => {}} />)
    expect(await screen.findByText('Your recent foods could not be loaded. Search still works.')).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Recent' })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await searchFor(userEvent.setup())
  })

  it('names the day when food goes to a day other than today', async () => {
    const { user } = renderSearch({ recent: [{ ...YOGURT, last_grams: 170 }], date: '2026-12-09' })
    vi.spyOn(api, 'addLog').mockResolvedValue({})
    await user.click(await screen.findByRole('button', { name: 'Add again' }))
    expect(api.addLog).toHaveBeenCalledWith({ date: '2026-12-09', food_id: 7, grams: 170 })
    expect(await screen.findByText('✓ Added 170 g to Wed 9 Dec')).toBeInTheDocument()
  })
})

describe('servings', () => {
  it('lets a food with a serving be added by the serving, and still sends grams', async () => {
    const { user } = renderSearch({ recent: [{ ...POT, last_grams: 100 }] })
    vi.spyOn(api, 'addLog').mockResolvedValue({})
    expect(await screen.findByText('Serving: 1 pot (150 g)')).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Unit for Yogurt pot'), 'servings')
    const servings = screen.getByLabelText('Servings of Yogurt pot')
    expect(servings).toHaveValue(1)
    expect(servings).toHaveAttribute('step', '0.5')
    expect(servings).toHaveAttribute('min', '0.5')
    await user.clear(servings)
    await user.type(servings, '1.5')
    expect(screen.getByText('Serving: 1 pot (150 g) · adding 225 g')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Add again' }))
    expect(api.addLog).toHaveBeenCalledWith({ date: TODAY, food_id: 8, grams: 225 })
    expect(await screen.findByText("✓ Added 225 g to today's log")).toBeInTheDocument()
  })

  it('keeps the chosen amount when switching back to grams', async () => {
    const { user } = renderSearch({ recent: [{ ...POT, last_grams: 100, serving_label: null }] })
    expect(await screen.findByText('Serving: 150 g')).toBeInTheDocument()
    const unit = screen.getByLabelText('Unit for Yogurt pot')
    await user.selectOptions(unit, 'servings')
    await user.selectOptions(unit, 'g')
    expect(screen.getByLabelText('Grams of Yogurt pot')).toHaveValue(150)
  })

  it('falls back to a sensible amount when switching units with the field empty', async () => {
    const { user } = renderSearch({ recent: [{ ...POT, last_grams: 100 }] })
    const unit = await screen.findByLabelText('Unit for Yogurt pot')
    await user.selectOptions(unit, 'servings')
    await user.clear(screen.getByLabelText('Servings of Yogurt pot'))
    await user.selectOptions(unit, 'g')
    expect(screen.getByLabelText('Grams of Yogurt pot')).toHaveValue(100)
  })

  it('offers grams only for a food without serving data', async () => {
    renderSearch({ recent: [{ ...YOGURT, last_grams: 100, serving_g: null, serving_label: null }] })
    expect(await screen.findByLabelText('Grams of Greek Yogurt')).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Serving:/)).not.toBeInTheDocument()
  })

  it('saves a custom food with its serving', async () => {
    const { user } = renderSearch()
    vi.spyOn(api, 'createFood').mockResolvedValue({ ...POT, id: 9, name: 'Lasagna', serving_g: 250, serving_label: '1 slice' })
    await user.click(screen.getByRole('button', { name: '+ Create custom food' }))
    await user.type(screen.getByLabelText('Food name'), 'Lasagna')
    await user.type(screen.getByLabelText('Calories (kcal)'), '160')
    await user.type(screen.getByLabelText('Serving size (g), optional'), '250')
    await user.type(screen.getByLabelText('Serving name, optional'), ' 1 slice ')
    await user.click(screen.getByRole('button', { name: 'Save food' }))

    expect(api.createFood).toHaveBeenCalledWith({
      name: 'Lasagna', brand: null, calories: 160, protein: 0, carbs: 0, fat: 0, fiber: 0, serving_g: 250, serving_label: '1 slice',
    })
    expect(await screen.findByLabelText('Unit for Lasagna')).toBeInTheDocument()
  })
})

describe('photos', () => {
  const PHOTO = new File(['pixels'], 'label.jpg', { type: 'image/jpeg' })
  const DRAFT = {
    name: 'Granola', brand: 'Brandless', calories: 418.2, protein: 9.1, carbs: 60, fat: 16.4, fiber: 7.3,
    serving_g: 55, serving_label: '2/3 cup (55g)',
  }

  function renderWithPhotos() {
    vi.spyOn(api, 'recentFoods').mockResolvedValue([])
    const handlers = { onLogged: vi.fn(), onAiUnavailable: vi.fn() }
    render(<FoodSearch date={TODAY} today={TODAY} canReadPhotos {...handlers} />)
    return { user: userEvent.setup(), ...handlers }
  }

  it('says nothing about photos or AI to someone who has not opted in', () => {
    renderSearch()
    expect(screen.queryByRole('button', { name: 'Read a nutrition label' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Photo of a meal' })).not.toBeInTheDocument()
    expect(screen.queryByText(/\bAI\b|photo/i)).not.toBeInTheDocument()
  })

  it('turns a label into a draft to check, saves it as a custom food, then offers to log it', async () => {
    const { user, onLogged } = renderWithPhotos()
    vi.spyOn(api, 'readPhoto').mockResolvedValue({ kind: 'label', draft: DRAFT, notice: '' })
    vi.spyOn(api, 'createFood').mockResolvedValue({ ...DRAFT, id: 12, source: 'custom' })
    vi.spyOn(api, 'addLog').mockResolvedValue({})

    await user.upload(screen.getByLabelText('Read a nutrition label: choose a photo'), PHOTO)

    // The draft is in the ordinary custom-food form, with the focus on it and a reminder to check it.
    const name = await screen.findByLabelText('Food name')
    expect(name).toHaveValue('Granola')
    expect(name).toHaveFocus()
    expect(screen.getByText('Check these against the label.')).toBeInTheDocument()
    expect(name).toHaveAccessibleDescription('Check these against the label. AI-generated, check before you log.')
    expect(screen.getAllByText(/AI-generated, check before you log\./).length).toBeGreaterThanOrEqual(1)
    expect(screen.getByLabelText('Brand, optional')).toHaveValue('Brandless')
    expect(screen.getByLabelText('Calories (kcal)')).toHaveValue(418.2)
    expect(screen.getByLabelText('Fiber (g)')).toHaveValue(7.3)
    expect(screen.getByLabelText('Serving size (g), optional')).toHaveValue(55)
    expect(screen.getByLabelText('Serving name, optional')).toHaveValue('2/3 cup (55g)')
    expect(api.createFood).not.toHaveBeenCalled() // nothing is saved until the person says so

    // The label said 16.4; the person corrects it before saving.
    await user.clear(screen.getByLabelText('Fat (g)'))
    await user.type(screen.getByLabelText('Fat (g)'), '14.6')
    await user.click(screen.getByRole('button', { name: 'Save food' }))

    expect(api.createFood).toHaveBeenCalledExactlyOnceWith({ ...DRAFT, fat: 14.6 })
    expect(api.addLog).not.toHaveBeenCalled() // saved, not logged
    await user.click(await screen.findByRole('button', { name: 'Add' }))
    expect(api.addLog).toHaveBeenCalledExactlyOnceWith({ date: TODAY, food_id: 12, grams: 100 })
    expect(onLogged).toHaveBeenCalledOnce()
  })

  it('fills in a draft without a brand or serving, and one that arrives while the form is already open', async () => {
    const { user } = renderWithPhotos()
    const bare = { ...DRAFT, name: 'Food from a label', brand: null, fiber: 0, serving_g: null, serving_label: null }
    vi.spyOn(api, 'readPhoto').mockResolvedValue({ kind: 'label', draft: bare, notice: '' })
    vi.spyOn(api, 'createFood').mockResolvedValue({ ...bare, id: 13, source: 'custom' })
    await user.click(screen.getByRole('button', { name: '+ Create custom food' }))
    await user.type(screen.getByLabelText('Food name'), 'Half typed')

    await user.upload(screen.getByLabelText('Read a nutrition label: choose a photo'), PHOTO)

    expect(await screen.findByDisplayValue('Food from a label')).toHaveFocus()
    expect(screen.getByLabelText('Brand, optional')).toHaveValue('')
    expect(screen.getByLabelText('Serving size (g), optional')).toHaveValue(null)
    await user.click(screen.getByRole('button', { name: 'Save food' }))
    expect(api.createFood).toHaveBeenCalledExactlyOnceWith(bare)
  })

  it('logs a food from a meal photo to the day on screen', async () => {
    const { user, onLogged } = renderWithPhotos()
    vi.spyOn(api, 'readPhoto').mockResolvedValue({
      kind: 'food', notice: '', items: [{ name: 'greek yogurt', grams: 150, candidates: [{ ...YOGURT, source: 'openfoodfacts' }] }],
    })
    vi.spyOn(api, 'addLog').mockResolvedValue({})

    await user.upload(screen.getByLabelText('Photo of a meal: choose a photo'), PHOTO)
    await user.click(await screen.findByRole('button', { name: 'Add' }))

    expect(api.addLog).toHaveBeenCalledExactlyOnceWith({ date: TODAY, food_id: 7, grams: 150 })
    expect(onLogged).toHaveBeenCalledOnce()
  })

  it('passes on that AI is no longer available', async () => {
    const { user, onAiUnavailable } = renderWithPhotos()
    vi.spyOn(api, 'readPhoto').mockRejectedValue(Object.assign(new Error('Not available'), { status: 404 }))
    await user.upload(screen.getByLabelText('Photo of a meal: choose a photo'), PHOTO)
    expect(await screen.findByRole('alert')).toHaveTextContent('Not available')
    expect(onAiUnavailable).toHaveBeenCalledOnce()
  })
})

describe('barcode lookup', () => {
  afterEach(() => { delete window.BarcodeDetector })

  async function typeBarcode(user, digits) {
    await user.click(screen.getByRole('button', { name: 'Scan or type a barcode' }))
    await user.type(screen.getByLabelText('Barcode digits'), digits)
    await user.click(screen.getByRole('button', { name: 'Look up' }))
  }

  it('finds a product from typed digits and shows it ready to add', async () => {
    const { user } = renderSearch()
    vi.spyOn(api, 'findBarcode').mockResolvedValue(POT)
    vi.spyOn(api, 'addLog').mockResolvedValue({})
    await typeBarcode(user, '5449 0000 00996')

    expect(api.findBarcode).toHaveBeenCalledWith('5449000000996')
    expect(await screen.findByText('Yogurt pot')).toBeInTheDocument()
    expect(screen.queryByTestId('search-source')).not.toBeInTheDocument()
    // The panel closes so the product sits right under the search box.
    expect(screen.queryByLabelText('Barcode digits')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Add' }))
    expect(api.addLog).toHaveBeenCalledWith({ date: TODAY, food_id: 8, grams: 100 })
  })

  it.each(['1234567', '123456789012345', '12345abc'])('refuses "%s" without calling the server', async (digits) => {
    const { user } = renderSearch()
    vi.spyOn(api, 'findBarcode')
    await typeBarcode(user, digits)
    expect(screen.getByRole('alert')).toHaveTextContent('A barcode is 8 to 14 digits.')
    expect(api.findBarcode).not.toHaveBeenCalled()
  })

  it('explains an unknown barcode and keeps the digits for correcting', async () => {
    const { user } = renderSearch()
    vi.spyOn(api, 'findBarcode').mockRejectedValue(Object.assign(new Error('Not found'), { status: 404 }))
    await typeBarcode(user, '12345678')
    expect(await screen.findByRole('alert')).toHaveTextContent('No food found for barcode 12345678. Search by name or create a custom food.')
    expect(screen.getByLabelText('Barcode digits')).toHaveValue('12345678')
  })

  it('passes on the reason when the food database cannot be reached', async () => {
    const { user } = renderSearch()
    vi.spyOn(api, 'findBarcode').mockRejectedValue(Object.assign(new Error('Food database is unavailable, try again shortly'), { status: 502 }))
    await typeBarcode(user, '12345678')
    expect(await screen.findByRole('alert')).toHaveTextContent('Food database is unavailable, try again shortly')
  })

  it('offers typing only, and says why, when the browser cannot read barcodes', async () => {
    const { user } = renderSearch()
    await user.click(screen.getByRole('button', { name: 'Scan or type a barcode' }))
    expect(screen.getByText(/Camera scanning is not available in this browser/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Scan with camera' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Close barcode' }))
    expect(screen.getByRole('button', { name: 'Scan or type a barcode' })).toBeInTheDocument()
  })

  it('offers the camera when the browser can read barcodes', async () => {
    window.BarcodeDetector = class {}
    const { user } = renderSearch()
    await user.click(screen.getByRole('button', { name: 'Scan or type a barcode' }))
    expect(screen.getByRole('button', { name: 'Scan with camera' })).toBeInTheDocument()
    expect(screen.queryByText(/Camera scanning is not available/)).not.toBeInTheDocument()
  })
})
