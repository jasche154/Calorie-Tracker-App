// Long edge of the photo that is sent. Claude's standard image size: small print on a label stays
// readable, at about half the tokens of the largest photo the newer models take.
export const MAX_EDGE_PX = 1568
// Heavier JPEG compression smears the small print on a label.
const JPEG_QUALITY = 0.85
const CANNOT_OPEN = 'That file could not be opened as a photo. Try a JPEG or PNG.'

/**
 * The photo redrawn no larger than MAX_EDGE_PX, as a JPEG blob. Only the pixels are redrawn, so where
 * and when it was taken, and on which phone, are not in the copy that is sent.
 */
export async function downscalePhoto(file) {
  let bitmap
  try {
    // Turned the way the camera held it, since the note that says so is dropped with the rest.
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
  } catch {
    throw new Error(CANNOT_OPEN)
  }
  const canvas = document.createElement('canvas')
  try {
    const scale = Math.min(1, MAX_EDGE_PX / Math.max(bitmap.width, bitmap.height))
    canvas.width = Math.round(bitmap.width * scale)
    canvas.height = Math.round(bitmap.height * scale)
    const context = canvas.getContext('2d')
    // JPEG has no transparency: without the white, see-through parts of a PNG come out black.
    context.fillStyle = '#fff'
    context.fillRect(0, 0, canvas.width, canvas.height)
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY))
    if (!blob) throw new Error(CANNOT_OPEN)
    return blob
  } catch {
    // No canvas to be had (a phone short of memory) or a photo it cannot draw: one plain message.
    throw new Error(CANNOT_OPEN)
  } finally {
    // Given back at once: phones keep little memory for canvases, and a photo is large.
    bitmap.close()
    canvas.width = 0
    canvas.height = 0
  }
}
