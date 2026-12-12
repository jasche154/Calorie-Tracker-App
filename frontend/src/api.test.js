import { describe, expect, it, vi } from 'vitest'
import { downscalePhoto } from './photo'
import {
  api, formatDay, labelOf, liftWeightLimits, setSignedOutHandler, shiftDate, targetInUnits, toDisplayWeight,
  toStoredKg, toStoredLiftKg, weightLimits,
} from './api'

// jsdom has no canvas, and what leaves the browser is the point of the test below.
vi.mock('./photo', () => ({ downscalePhoto: vi.fn() }))

describe('weight limits', () => {
  it.each(['imperial', 'metric'])('every value the %s form accepts is stored inside the API range', (units) => {
    const { min, max } = weightLimits(units)
    expect(toStoredKg(min, units)).toBe(30)
    expect(toStoredKg(max, units)).toBeLessThanOrEqual(350)
  })

  it('a stored weight at the limit is displayed inside the form limits', () => {
    expect(toDisplayWeight(30, 'imperial')).toBeGreaterThanOrEqual(weightLimits('imperial').min)
    expect(toDisplayWeight(350, 'imperial')).toBeLessThanOrEqual(weightLimits('imperial').max)
  })

  it('keeps a typed weight at 0.01 kg so it reads back unchanged', () => {
    expect(toDisplayWeight(toStoredKg(180, 'imperial'), 'imperial')).toBe(180)
  })
})

describe('lifting weights', () => {
  it.each(['imperial', 'metric'])('every value the %s form accepts is stored inside the API range', (units) => {
    const { min, max } = liftWeightLimits(units)
    expect(toStoredLiftKg(min, units)).toBe(0)
    expect(toStoredLiftKg(max, units)).toBeLessThanOrEqual(500)
    expect(toStoredLiftKg(max * 2, units)).toBe(500)
  })

  it('allows light weights that would be out of range for a body weight', () => {
    expect(toStoredLiftKg(5, 'metric')).toBe(5)
    expect(toDisplayWeight(toStoredLiftKg(25, 'imperial'), 'imperial')).toBe(25)
  })

  it('reads back every weight the pounds form can show exactly as it was saved', () => {
    // Prefill -> save -> prefill must not drift, or the same weight looks like a new one each session.
    for (let tenths = 0; tenths <= liftWeightLimits('imperial').max * 10; tenths += 1) {
      const shown = tenths / 10
      const stored = toStoredLiftKg(shown, 'imperial')
      if (toDisplayWeight(stored, 'imperial') !== shown) throw new Error(`${shown} lb reads back as ${toDisplayWeight(stored, 'imperial')}`)
      expect(toStoredLiftKg(toDisplayWeight(stored, 'imperial'), 'imperial')).toBe(stored)
    }
  })
})

describe("next targets in the user's units", () => {
  const slot = (targets) => ({ rep_min: 8, rep_max: 12, targets: { message: 'In kg.', ...targets } })
  // 135 lb is stored as 61.24 kg.
  const after135 = (step_kg, reason = 'add_weight') => slot({ weight_kg: 61.24 + step_kg, step_kg, reason })

  it('leaves kg as the planner worded it', () => {
    expect(targetInUnits(after135(2.5), 'metric')).toEqual({ weight: 63.7, message: 'In kg.' })
  })

  it.each([[2.5, 5, 140], [5, 10, 145], [1, 2.5, 137.5]])('turns a %s kg step into %s lb on the bar', (stepKg, stepLb, weight) => {
    const target = targetInUnits(after135(stepKg), 'imperial')
    expect(target.weight).toBe(weight)
    expect(target.message).toBe(`Every set reached 12 reps, so add ${stepLb} lb and aim for 8. Small jumps you can repeat beat big ones.`)
    // What is suggested is saved and read back unchanged.
    expect(toDisplayWeight(toStoredLiftKg(weight, 'imperial'), 'imperial')).toBe(weight)
  })

  it('words a step back down in pounds too', () => {
    const target = targetInUnits(after135(-6.24, 'deload'), 'imperial')
    expect(target.weight).toBe(120)
    expect(target.message).toContain('Drop to about 120 lb and build back up, or hold at 135 lb.')
  })

  it('keeps a step too small for a plate instead of rounding it away', () => {
    // 8.8 lb (4 kg) coming down half a kilo.
    expect(targetInUnits(slot({ weight_kg: 3.5, step_kg: -0.5, reason: 'deload' }), 'imperial').weight).toBe(7.7)
  })

  it('shows a weight that did not change exactly as it was logged', () => {
    const hold = slot({ weight_kg: toStoredLiftKg(136, 'imperial'), step_kg: 0, reason: 'add_rep' })
    expect(targetInUnits(hold, 'imperial')).toEqual({ weight: 136, message: 'In kg.' })
    expect(targetInUnits(slot({ weight_kg: null, step_kg: 0, reason: 'start' }), 'imperial').weight).toBeNull()
  })
})

describe('request errors', () => {
  const respond = (status, body) =>
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body), { status }))

  it('names the field the way the user knows it and drops the Pydantic prefixes', async () => {
    respond(422, { detail: [
      { loc: ['body', 'weight_kg'], msg: 'Input should be greater than or equal to 30' },
      { loc: ['body', 'date'], msg: 'Value error, Date must be from 2000-01-01 to tomorrow' },
    ] })
    await expect(api.addWeight({})).rejects.toThrow(
      'Weight (kg): should be greater than or equal to 30, Date: Date must be from 2000-01-01 to tomorrow',
    )
  })

  it('does not show a regular expression to someone who mistyped their email', async () => {
    respond(422, { detail: [{ loc: ['body', 'email'], msg: "String should match pattern '^[A-Za-z0-9._+-]+@'" }] })
    await expect(api.requestCode('me@localhost')).rejects.toThrow('Email: enter a full address, like name@example.com')
  })

  it('survives a validation item without a message or field', async () => {
    respond(422, { detail: [{}] })
    await expect(api.addWeight({})).rejects.toThrow('Request: ')
  })

  it('carries the status so the app can tell "no profile yet" from a failure', async () => {
    respond(404, { detail: 'No profile yet' })
    await expect(api.getProfile()).rejects.toMatchObject({ status: 404, message: 'No profile yet' })
  })
})

describe('a session that has ended', () => {
  const respond401 = () =>
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: 'Sign in to continue' }), { status: 401 }))

  it('tells the app, so it can show the sign-in screen', async () => {
    const onSignedOut = vi.fn()
    setSignedOutHandler(onSignedOut)
    respond401()
    await expect(api.getLog('2026-12-11')).rejects.toMatchObject({ status: 401 })
    expect(onSignedOut).toHaveBeenCalledOnce()
  })

  it('does not fire for the sign-in calls themselves', async () => {
    const onSignedOut = vi.fn()
    setSignedOutHandler(onSignedOut)
    respond401()
    await expect(api.me()).rejects.toMatchObject({ status: 401 })
    expect(onSignedOut).not.toHaveBeenCalled()
  })
})

describe('days', () => {
  it('steps across month, year and leap-day boundaries', () => {
    expect(shiftDate('2026-12-01', -1)).toBe('2026-11-30')
    expect(shiftDate('2026-12-31', 1)).toBe('2027-01-01')
    expect(shiftDate('2024-03-01', -1)).toBe('2024-02-29')
  })

  it('names a day briefly, adding the year only when it is not this year', () => {
    expect(formatDay('2026-12-09', '2026-12-11')).toBe('Wed 9 Dec')
    expect(formatDay('2025-12-31', '2026-01-01')).toBe('Wed 31 Dec 2025')
  })
})

describe('new calls', () => {
  const answer = (body) => vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body)))

  it('edits a log entry with PATCH', async () => {
    answer({})
    await api.editLog(3, { grams: 250 })
    expect(fetch).toHaveBeenCalledWith('/api/log/3', expect.objectContaining({ method: 'PATCH', body: '{"grams":250}' }))
  })

  it('only limits the weigh-in list when asked to', async () => {
    answer([])
    await api.getWeights(7)
    await api.getWeights()
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/weights?limit=7', '/api/weights'])
  })

  it('sends only the recipe filters that are set, and thumbs and servings in the body', async () => {
    answer({})
    await api.recipeSuggestions('2026-12-11', '')
    await api.recipeSuggestions('2026-12-11', 'dinner')
    await api.searchRecipes('black bean')
    await api.searchRecipes('')
    await api.rateRecipe('chicken-tacos', null)
    await api.logRecipe('chicken-tacos', { date: '2026-12-11', servings: 1.5 })
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/recipes/suggestions?date=2026-12-11',
      '/api/recipes/suggestions?date=2026-12-11&meal_type=dinner',
      '/api/recipes?limit=100&q=black+bean',
      '/api/recipes?limit=100',
      '/api/recipes/chicken-tacos/rating',
      '/api/recipes/chicken-tacos/log',
    ])
    expect(fetch.mock.calls[4][1]).toMatchObject({ method: 'PUT', body: '{"rating":null}' })
    expect(fetch.mock.calls[5][1]).toMatchObject({ method: 'POST', body: '{"date":"2026-12-11","servings":1.5}' })
  })

  it('writes recipe data ids as words', () => {
    expect(labelOf('east_asian')).toBe('East Asian')
    expect(labelOf('vegan')).toBe('Vegan')
  })

  it('asks for the check-in with the browser\'s date', async () => {
    answer({})
    await api.getCheckin()
    expect(fetch.mock.calls[0][0]).toMatch(/^\/api\/checkin\?today=\d{4}-\d{2}-\d{2}$/)
  })

  it('opts in to AI with an explicit yes, opts out with DELETE, and sends a question with the date', async () => {
    answer({})
    await api.getAiStatus()
    await api.aiOptIn('The text shown.')
    await api.aiOptOut()
    await api.askCoach('More protein?')
    expect(fetch.mock.calls.map(([url, options]) => [url, options.method ?? 'GET'])).toEqual([
      ['/api/ai/status', 'GET'], ['/api/ai/consent', 'PUT'], ['/api/ai/consent', 'DELETE'], ['/api/ai/coach', 'POST'],
    ])
    expect(fetch.mock.calls[1][1].body).toBe('{"accept":true,"disclosure":"The text shown."}')
    expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({ question: 'More protein?', today: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) })
  })

  it('scales a photo down before it leaves the browser, and sends the smaller copy as it is', async () => {
    const taken = new File(['pixels and where they were taken'], 'lunch.heic', { type: 'image/heic' })
    const smaller = new Blob(['pixels'], { type: 'image/jpeg' })
    answer({ kind: 'food', items: [] })
    downscalePhoto.mockImplementation(async () => {
      expect(fetch).not.toHaveBeenCalled()
      return smaller
    })

    expect(await api.readPhoto('food', taken)).toEqual({ kind: 'food', items: [] })

    expect(downscalePhoto).toHaveBeenCalledExactlyOnceWith(taken)
    const [url, options] = fetch.mock.calls[0]
    expect(url).toBe('/api/foods/recognize?kind=food')
    expect(options.method).toBe('POST')
    expect(options.headers).toEqual({ 'Content-Type': 'image/jpeg' })
    expect(options.body).toBe(smaller) // not the original, and not turned into JSON
  })

  it('sends nothing when the photo cannot be scaled down', async () => {
    answer({})
    downscalePhoto.mockRejectedValue(new Error('That file could not be opened as a photo. Try a JPEG or PNG.'))
    await expect(api.readPhoto('label', new File(['%PDF'], 'scan.pdf'))).rejects.toThrow('could not be opened as a photo')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('asks for recent foods and for a barcode', async () => {
    answer([])
    await api.recentFoods()
    await api.findBarcode('5449000000996')
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/foods/recent?limit=10', '/api/foods/barcode/5449000000996'])
  })
})
