/** Longest side of a stored agent photo: crisp at the panel's largest size on a 2x screen. */
const AVATAR_PX = 256
/** `profiles.set_asset` refuses anything larger. */
export const AVATAR_MAX_BYTES = 2_000_000

/** A picked image file as a centre-cropped square JPEG data URL, or null when it can't be read. */
export async function avatarDataUrl(file: File): Promise<null | string> {
  let bitmap: ImageBitmap

  try {
    bitmap = await createImageBitmap(file)
  } catch {
    return null
  }

  const side = Math.min(bitmap.width, bitmap.height)
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = Math.min(AVATAR_PX, side)
  const ctx = canvas.getContext('2d')

  if (!ctx) {
    return null
  }

  ctx.drawImage(
    bitmap,
    (bitmap.width - side) / 2,
    (bitmap.height - side) / 2,
    side,
    side,
    0,
    0,
    canvas.width,
    canvas.height
  )
  bitmap.close()

  return canvas.toDataURL('image/jpeg', 0.9)
}

/** Bot Mode stores a still copy of a bot's drawn character as its avatar at exactly 160x160 (pets
 *  are 96x104, uploads 256). That size tells a character snapshot from a real picture, so a
 *  character can be drawn inset in a round frame while a photo fills it. */
export function isBackfilledFacePng(dataUrl: null | string | undefined) {
  if (!dataUrl || typeof dataUrl !== 'string' || !dataUrl.startsWith('data:image/png;base64,')) {
    return false
  }

  try {
    const bin = atob(dataUrl.slice('data:image/png;base64,'.length).slice(0, 48))

    if (bin.length < 24) {
      return false
    }

    const w = (bin.charCodeAt(16) << 24) | (bin.charCodeAt(17) << 16) | (bin.charCodeAt(18) << 8) | bin.charCodeAt(19)
    const h = (bin.charCodeAt(20) << 24) | (bin.charCodeAt(21) << 16) | (bin.charCodeAt(22) << 8) | bin.charCodeAt(23)

    return w === 160 && h === 160
  } catch {
    return false
  }
}
