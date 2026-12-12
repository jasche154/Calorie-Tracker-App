import { afterEach, expect, it, vi } from 'vitest'
import { downscalePhoto, MAX_EDGE_PX } from './photo'

const PHOTO = new File(['pixels and a location'], 'lunch.jpg', { type: 'image/jpeg' })
const SMALLER = new Blob(['pixels'], { type: 'image/jpeg' })

/** jsdom has no canvas: stand in for the browser's, and record what was drawn and exported. */
function fakeBrowser({ width, height, exported = SMALLER }) {
  const drawn = []
  const filled = []
  const bitmap = { width, height, close: vi.fn() }
  vi.stubGlobal('createImageBitmap', vi.fn(async () => bitmap))
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage: (...args) => drawn.push(args), fillRect: (...args) => filled.push(args) })
  const toBlob = vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => done(exported))
  return { drawn, filled, bitmap, toBlob }
}

afterEach(() => vi.unstubAllGlobals())

it.each([
  ['a wide photo', 4032, 3024, 1568, 1176],
  ['a tall photo', 3024, 4032, 1176, 1568],
  ['a photo already small enough', 800, 600, 800, 600],
])('redraws %s no larger than the limit, as a JPEG', async (_name, width, height, drawnWidth, drawnHeight) => {
  const { drawn, filled, bitmap, toBlob } = fakeBrowser({ width, height })

  expect(await downscalePhoto(PHOTO)).toBe(SMALLER)

  expect(Math.max(drawnWidth, drawnHeight)).toBeLessThanOrEqual(MAX_EDGE_PX)
  expect(drawn).toEqual([[bitmap, 0, 0, drawnWidth, drawnHeight]])
  expect(filled).toEqual([[0, 0, drawnWidth, drawnHeight]]) // white under a see-through PNG
  expect(toBlob).toHaveBeenCalledExactlyOnceWith(expect.any(Function), 'image/jpeg', expect.any(Number))
  // Turned the way it was taken, because the note that says so does not survive the redraw.
  expect(createImageBitmap).toHaveBeenCalledExactlyOnceWith(PHOTO, { imageOrientation: 'from-image' })
  expect(bitmap.close).toHaveBeenCalledOnce()
})

it('says so plainly when the file is not a photo the browser can open', async () => {
  vi.stubGlobal('createImageBitmap', vi.fn(async () => { throw new DOMException('The source image could not be decoded.') }))
  await expect(downscalePhoto(new File(['%PDF'], 'scan.pdf'))).rejects.toThrow(
    'That file could not be opened as a photo. Try a JPEG or PNG.',
  )
})

it('says so plainly when the browser cannot export the redrawn photo', async () => {
  fakeBrowser({ width: 100, height: 100, exported: null })
  await expect(downscalePhoto(PHOTO)).rejects.toThrow('That file could not be opened as a photo.')
})

it('says so plainly when the browser has no canvas to give, and still lets go of the photo', async () => {
  const { bitmap } = fakeBrowser({ width: 800, height: 600 })
  HTMLCanvasElement.prototype.getContext.mockReturnValue(null)
  await expect(downscalePhoto(PHOTO)).rejects.toThrow('That file could not be opened as a photo.')
  expect(bitmap.close).toHaveBeenCalledOnce()
})
