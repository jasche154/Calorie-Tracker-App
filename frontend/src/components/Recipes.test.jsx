import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, it, vi } from 'vitest'
import { api } from '../api'
import Recipes from './Recipes'

const TODAY = '2026-12-11'
const OPTIONS = {
  meal_types: ['breakfast', 'lunch', 'dinner', 'snack'],
  styles: ['east_asian', 'italian', 'mexican'],
  diet_flags: ['vegetarian', 'vegan', 'gluten_free', 'dairy_free'],
  ingredients: [{ id: 'peanut_butter', name: 'Peanut butter' }, { id: 'tofu_firm', name: 'Tofu, firm' }],
}
const SETTINGS = { diet: ['vegan'], exclude_ingredients: [], styles: ['mexican'] }
const recipe = (id, name, extra = {}) => ({
  id, name, minutes: 20, servings: 2, meal_types: ['dinner'], styles: ['mexican'], diet: {}, rating: null,
  per_serving: { calories: 450.4, protein: 35.2, carbs: 40.3, fat: 12.1, fiber: 5 }, ...extra,
})
const TACOS = recipe('tacos', 'Chicken Tacos', { score: 0.9, reason: 'Fits your remaining 640 kcal at 450 kcal a serving. Matches mexican' })
const PASTA = recipe('pasta', 'Tomato Pasta', { score: 0.7, reason: 'Fits your remaining 640 kcal at 450 kcal a serving' })
const IDEAS = {
  date: TODAY, remaining: { calories: 640, protein: 52, carbs: 80, fat: 20 }, styles: ['mexican'],
  suggestions: [TACOS, PASTA], message: null,
}
const FULL_TACOS = {
  ...TACOS, serving_g: 310, tips: 'Warm the tortillas first.',
  ingredients: [
    { ingredient_id: 'egg', grams: 150, name: 'Egg', note: '3 eggs, beaten' },
    { ingredient_id: 'tortilla', grams: 120, name: 'Corn tortilla' },
  ],
  steps: ['Cook the chicken.', 'Fill the tortillas.'],
}

let user
let onLogged
beforeEach(() => {
  user = userEvent.setup()
  onLogged = vi.fn()
  vi.spyOn(api, 'recipeOptions').mockResolvedValue(OPTIONS)
  vi.spyOn(api, 'recipePreferences').mockResolvedValue({ settings: SETTINGS, liked: [], disliked: [] })
  vi.spyOn(api, 'recipeSuggestions').mockResolvedValue(IDEAS)
  vi.spyOn(api, 'saveRecipeSettings').mockImplementation(async (settings) => ({ settings }))
  vi.spyOn(api, 'rateRecipe').mockResolvedValue({})
})

async function renderRecipes() {
  render(<Recipes today={TODAY} onLogged={onLogged} />)
  await screen.findByRole('button', { name: 'Mexican' })
  return within(await screen.findByRole('list', { name: 'Ideas for what you have left today' }))
}

const card = (name) => screen.getByRole('heading', { name }).closest('li')

it('shows what is left today and ideas with their macros written out', async () => {
  const ideas = await renderRecipes()

  expect(api.recipeSuggestions).toHaveBeenCalledWith(TODAY, '')
  expect(screen.getByTestId('remaining')).toHaveTextContent('640 kcal and 52 g protein left today.')
  expect(ideas.getAllByRole('listitem')).toHaveLength(2)
  expect(card('Chicken Tacos')).toHaveTextContent('20 min · 450 kcal · Protein 35 g · Carbs 40 g · Fat 12 g per serving')
  expect(card('Chicken Tacos')).toHaveTextContent('Fits your remaining 640 kcal at 450 kcal a serving. Matches mexican.')
  expect(screen.getByRole('link', { name: 'USDA FoodData Central' })).toHaveAttribute('href', 'https://fdc.nal.usda.gov')
})

it('toggles a thumbs up, and takes it back when pressed again', async () => {
  await renderRecipes()
  const thumb = () => screen.getByRole('button', { name: 'Thumbs up: Chicken Tacos' })
  expect(thumb()).toHaveAttribute('aria-pressed', 'false')

  await user.click(thumb())
  expect(api.rateRecipe).toHaveBeenLastCalledWith('tacos', 'up')
  expect(thumb()).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('heading', { name: 'Chicken Tacos' })).toBeInTheDocument() // stays where it is

  await user.click(thumb())
  expect(api.rateRecipe).toHaveBeenLastCalledWith('tacos', null)
  expect(thumb()).toHaveAttribute('aria-pressed', 'false')
})

it('removes a card on thumbs down, says so, and keeps keyboard focus on the page', async () => {
  const ideas = await renderRecipes()

  await user.click(screen.getByRole('button', { name: 'Thumbs down: Chicken Tacos' }))

  expect(api.rateRecipe).toHaveBeenCalledWith('tacos', 'down')
  expect(ideas.queryByRole('heading', { name: 'Chicken Tacos' })).not.toBeInTheDocument()
  expect(ideas.getByRole('heading', { name: 'Tomato Pasta' })).toBeInTheDocument()
  expect(screen.getByText(/^Chicken Tacos won't be suggested again\./)).toHaveAttribute('role', 'status')
  expect(screen.getByRole('heading', { name: 'Ideas for what you have left today' })).toHaveFocus()
})

it('keeps the card and explains when a thumb cannot be saved', async () => {
  api.rateRecipe.mockRejectedValue(new Error('Failed to fetch'))
  await renderRecipes()
  await user.click(screen.getByRole('button', { name: 'Thumbs down: Chicken Tacos' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save that: Failed to fetch')
  expect(screen.getByRole('heading', { name: 'Chicken Tacos' })).toBeInTheDocument()
})

it('asks again when the meal changes', async () => {
  await renderRecipes()
  expect(screen.getByRole('button', { name: 'Any' })).toHaveAttribute('aria-pressed', 'true')

  await user.click(screen.getByRole('button', { name: 'Dinner' }))

  expect(screen.getByRole('button', { name: 'Dinner' })).toHaveAttribute('aria-pressed', 'true')
  await waitFor(() => expect(api.recipeSuggestions).toHaveBeenLastCalledWith(TODAY, 'dinner'))
})

it('starts from the saved styles, and remembers a newly picked one', async () => {
  await renderRecipes()
  expect(screen.getByRole('button', { name: 'Mexican' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('button', { name: 'East Asian' })).toHaveAttribute('aria-pressed', 'false')

  await user.click(screen.getByRole('button', { name: 'Italian' }))

  expect(api.saveRecipeSettings).toHaveBeenCalledWith({ ...SETTINGS, styles: ['mexican', 'italian'] })
  expect(screen.getByRole('button', { name: 'Italian' })).toHaveAttribute('aria-pressed', 'true')
  await waitFor(() => expect(api.recipeSuggestions).toHaveBeenCalledTimes(2))
})

it('shows saved diet choices as settings that can be edited, not questions', async () => {
  await renderRecipes()
  expect(screen.getByText('Your diet settings: Vegan')).toBeInTheDocument()
  expect(screen.getByLabelText('Vegan')).toBeChecked()

  await user.click(screen.getByLabelText('Gluten Free'))
  expect(api.saveRecipeSettings).toHaveBeenLastCalledWith({ ...SETTINGS, diet: ['vegan', 'gluten_free'] })

  await user.selectOptions(screen.getByLabelText('Ingredient to leave out'), 'Tofu, firm')
  await user.click(screen.getByRole('button', { name: 'Leave out' }))
  expect(api.saveRecipeSettings).toHaveBeenLastCalledWith({
    diet: ['vegan', 'gluten_free'], exclude_ingredients: ['tofu_firm'], styles: ['mexican'],
  })
  expect(await screen.findByText('Your diet settings: Vegan, Gluten Free, no Tofu, firm')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Allow Tofu, firm again' }))
  expect(api.saveRecipeSettings).toHaveBeenLastCalledWith({ ...SETTINGS, diet: ['vegan', 'gluten_free'] })
})

it('puts a setting back and says why when it cannot be saved', async () => {
  api.saveRecipeSettings.mockRejectedValue(new Error('Failed to fetch'))
  await renderRecipes()
  await user.click(screen.getByLabelText('Vegetarian'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Your choice could not be saved: Failed to fetch')
  expect(screen.getByLabelText('Vegetarian')).not.toBeChecked()
})

it('logs "I ate this" with the servings, confirms in the card and updates what is left', async () => {
  vi.spyOn(api, 'logRecipe').mockResolvedValue({ id: 9, calories: 675.6, protein: 52.8, carbs: 60.5, fat: 18.2 })
  await renderRecipes()
  const tacos = within(card('Chicken Tacos'))
  const servings = tacos.getByLabelText('Servings of Chicken Tacos')
  expect(servings).toHaveValue(1)

  await user.clear(servings)
  await user.type(servings, '1.5')
  await user.click(tacos.getByRole('button', { name: 'I ate this' }))

  expect(api.logRecipe).toHaveBeenCalledWith('tacos', { date: TODAY, servings: 1.5 })
  expect(await tacos.findByText("✓ Added 1.5 servings to today's log")).toHaveAttribute('role', 'status')
  expect(onLogged).toHaveBeenCalledOnce()
  // Over the calories now: shown as nothing left, never as a negative number or a telling-off.
  expect(screen.getByTestId('remaining')).toHaveTextContent('0 kcal and 0 g protein left today.')
  expect(api.recipeSuggestions).toHaveBeenCalledOnce() // the cards do not reshuffle under the finger
})

it('reports a failed "I ate this" in the card without claiming success', async () => {
  vi.spyOn(api, 'logRecipe').mockRejectedValue(new Error('That is more than one log entry can hold (5000 g).'))
  await renderRecipes()
  await user.click(within(card('Tomato Pasta')).getByRole('button', { name: 'I ate this' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('more than one log entry can hold')
  expect(onLogged).not.toHaveBeenCalled()
  expect(screen.getByTestId('remaining')).toHaveTextContent('640 kcal')
})

it('opens a recipe with its ingredients, the cook\'s own notes and the steps', async () => {
  vi.spyOn(api, 'getRecipe').mockResolvedValue(FULL_TACOS)
  await renderRecipes()
  const tacos = within(card('Chicken Tacos'))
  const toggle = tacos.getByRole('button', { name: 'Show recipe' })
  expect(toggle).toHaveAttribute('aria-expanded', 'false')

  await user.click(toggle)

  expect(api.getRecipe).toHaveBeenCalledWith('tacos')
  expect(await tacos.findByText('3 eggs, beaten', { exact: false })).toBeInTheDocument()
  expect(tacos.getByText('150 g Egg', { exact: false })).toBeInTheDocument()
  expect(tacos.getByText('Fill the tortillas.')).toBeInTheDocument()
  expect(tacos.getByText('Warm the tortillas first.', { exact: false })).toBeInTheDocument()
  expect(tacos.getByText('Makes 2 servings of about 310 g.', { exact: false })).toBeInTheDocument()
  const hide = tacos.getByRole('button', { name: 'Hide recipe' })
  expect(hide).toHaveAttribute('aria-expanded', 'true')

  await user.click(hide)
  await user.click(tacos.getByRole('button', { name: 'Show recipe' }))
  expect(api.getRecipe).toHaveBeenCalledOnce() // kept, not fetched again
})

it('says so when a recipe cannot be opened', async () => {
  vi.spyOn(api, 'getRecipe').mockRejectedValue(new Error('Failed to fetch'))
  await renderRecipes()
  await user.click(within(card('Chicken Tacos')).getByRole('button', { name: 'Show recipe' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The recipe could not be loaded: Failed to fetch')
})

it('searches all recipes, and a thumbs down there also drops the idea above', async () => {
  vi.spyOn(api, 'searchRecipes').mockResolvedValue({ query: 'taco', results: [{ ...TACOS, reason: undefined }] })
  const ideas = await renderRecipes()
  expect(screen.getByRole('button', { name: 'Show all' })).toBeInTheDocument()

  await user.type(screen.getByLabelText('Search recipes'), ' taco ')
  await user.click(screen.getByRole('button', { name: 'Search' }))

  expect(api.searchRecipes).toHaveBeenCalledWith('taco')
  const results = within(await screen.findByRole('list', { name: 'Browse all recipes' }))
  const thumb = results.getByRole('button', { name: 'Thumbs down: Chicken Tacos' })
  await user.click(thumb)

  expect(thumb).toHaveAttribute('aria-pressed', 'true') // still listed here, so it can be taken back
  expect(ideas.queryByRole('heading', { name: 'Chicken Tacos' })).not.toBeInTheDocument()
})

it('explains an empty search and a failed one in plain words', async () => {
  vi.spyOn(api, 'searchRecipes').mockResolvedValueOnce({ query: 'zzz', results: [] }).mockRejectedValueOnce(new Error('Failed to fetch'))
  await renderRecipes()
  await user.type(screen.getByLabelText('Search recipes'), 'zzz')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  expect(await screen.findByText(/No recipes match that/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Search' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Recipes could not be searched: Failed to fetch')
})

it('shows the reason when nothing fits, with no cards', async () => {
  const message = 'You have about 80 kcal left today; nothing here is that small.'
  api.recipeSuggestions.mockResolvedValue({ ...IDEAS, remaining: { ...IDEAS.remaining, calories: 80 }, suggestions: [], message })
  render(<Recipes today={TODAY} onLogged={onLogged} />)
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(screen.queryByRole('list', { name: 'Ideas for what you have left today' })).not.toBeInTheDocument()
})

it('offers to try again when ideas cannot be loaded, and still works without the filters', async () => {
  api.recipeSuggestions.mockRejectedValueOnce(new Error('Failed to fetch'))
  api.recipeOptions.mockRejectedValue(new Error('Failed to fetch'))
  render(<Recipes today={TODAY} onLogged={onLogged} />)
  expect(await screen.findByText('Recipe ideas could not be loaded: Failed to fetch')).toBeInTheDocument()
  expect(screen.getByText('The filters could not be loaded: Failed to fetch')).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Try again' }))

  expect(await screen.findByRole('heading', { name: 'Chicken Tacos' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Refresh ideas' })).toBeInTheDocument()
})

it('offers no more servings than one log entry can hold', async () => {
  api.recipeSuggestions.mockResolvedValue({ ...IDEAS, suggestions: [{ ...TACOS, max_servings: 6.75 }, PASTA] })
  await renderRecipes()
  expect(screen.getByLabelText('Servings of Chicken Tacos')).toHaveAttribute('max', '6.75')
  expect(screen.getByLabelText('Servings of Tomato Pasta')).toHaveAttribute('max', '10')
})

it('shows the newest search, even when an older one answers last', async () => {
  let answerFirst
  vi.spyOn(api, 'searchRecipes')
    .mockReturnValueOnce(new Promise((resolve) => { answerFirst = resolve }))
    .mockResolvedValueOnce({ query: 'pasta', results: [{ ...PASTA, reason: undefined }] })
  await renderRecipes()
  const box = screen.getByLabelText('Search recipes')
  await user.type(box, 'taco{Enter}')
  await user.clear(box)
  await user.type(box, 'pasta{Enter}')
  const results = within(await screen.findByRole('list', { name: 'Browse all recipes' }))
  expect(results.getByRole('heading', { name: 'Tomato Pasta' })).toBeInTheDocument()

  await act(async () => answerFirst({ query: 'taco', results: [{ ...TACOS, reason: undefined }] }))
  expect(results.queryByRole('heading', { name: 'Chicken Tacos' })).not.toBeInTheDocument()
  expect(results.getByRole('heading', { name: 'Tomato Pasta' })).toBeInTheDocument()
})

it('keeps the second of two quick setting changes when the first answer comes back', async () => {
  let answerFirst
  api.saveRecipeSettings
    .mockReturnValueOnce(new Promise((resolve) => { answerFirst = resolve }))
    .mockImplementation(async (next) => ({ settings: next }))
  await renderRecipes()
  await user.click(screen.getByLabelText('Gluten Free'))
  await user.click(screen.getByLabelText('Vegetarian'))
  await act(async () => answerFirst({ settings: { ...SETTINGS, diet: ['vegan', 'gluten_free'] } }))

  expect(screen.getByLabelText('Vegetarian')).toBeChecked()
  expect(screen.getByLabelText('Gluten Free')).toBeChecked()
})

it('puts a failed choice back at once, even when the server cannot be asked what it holds', async () => {
  await renderRecipes()
  api.saveRecipeSettings.mockRejectedValue(new Error('Failed to fetch'))
  api.recipePreferences.mockRejectedValue(new Error('Failed to fetch'))
  await user.click(screen.getByLabelText('Vegetarian'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Your choice could not be saved')
  expect(screen.getByLabelText('Vegetarian')).not.toBeChecked()
  expect(screen.getByLabelText('Vegan')).toBeChecked()
})
