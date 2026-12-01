// Electron 44 replaced clipboard.readImage() with the W3C-shaped clipboard.read(): the clipboard is a
// list of items, each offering MIME types fetched lazily as Blobs. This picks the first image on it
// and hands back PNG bytes, the format the composer stores pastes in.

export interface ClipboardItemLike {
  readonly types: string[]
  getType(type: string): Promise<unknown>
}

/** Re-encodes non-PNG image bytes (TIFF from macOS screenshots, JPEG, ...) as PNG; empty when the
 *  bytes are not an image Electron can decode. */
export type ToPng = (bytes: Buffer) => Buffer

export async function readClipboardImagePng(
  read: () => Promise<ClipboardItemLike[]>,
  toPng: ToPng
): Promise<Buffer | null> {
  for (const item of await read()) {
    const type = item.types.find(t => t === 'image/png') ?? item.types.find(t => t.startsWith('image/'))

    if (!type) {
      continue
    }

    const blob = await item.getType(type)

    if (!(blob instanceof Blob)) {
      continue
    }

    const bytes = Buffer.from(await blob.arrayBuffer())
    const png = type === 'image/png' ? bytes : toPng(bytes)

    if (png.length) {
      return png
    }
  }

  return null
}
