import assert from 'node:assert/strict'

import { test } from 'vitest'

import { type ClipboardItemLike, readClipboardImagePng } from './clipboard-image'

const item = (payloads: Record<string, Blob | string>): ClipboardItemLike => ({
  types: Object.keys(payloads),
  getType: async type => payloads[type]
})

const reencode = (bytes: Buffer) => Buffer.concat([Buffer.from('PNG:'), bytes])

test('a PNG on the clipboard comes back byte for byte', async () => {
  const png = await readClipboardImagePng(async () => [item({ 'image/png': new Blob(['png-bytes']) })], reencode)

  assert.equal(png?.toString(), 'png-bytes')
})

test('another image type is re-encoded as PNG, and text items are skipped', async () => {
  const png = await readClipboardImagePng(
    async () => [item({ 'text/plain': 'hello' }), item({ 'image/tiff': new Blob(['tiff']) })],
    reencode
  )

  assert.equal(png?.toString(), 'PNG:tiff')
})

test('no image, or one Electron cannot decode, reads as empty', async () => {
  assert.equal(await readClipboardImagePng(async () => [item({ 'text/plain': 'hello' })], reencode), null)
  assert.equal(await readClipboardImagePng(async () => [item({ 'image/bmp': new Blob(['x']) })], () => Buffer.alloc(0)), null)
})
