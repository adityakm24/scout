import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PIXEL_KINDS, PixelBot, pixelColor, pixelKind, pixelShapeString } from './pixel-bot'

describe('pixel bots', () => {
  it('draw every silhouette with a body and two eyes, picked by name unless one is pinned', () => {
    for (const kind of PIXEL_KINDS) {
      const { container, unmount } = render(
        <PixelBot color="#3b6cff" name="nova" shape={pixelShapeString(kind)} size={36} />
      )

      const svg = container.querySelector('svg[data-bot-face="nova"]')!
      expect(svg.getAttribute('data-px-kind')).toBe(kind)
      expect(svg.querySelectorAll('rect').length).toBeGreaterThan(8)
      unmount()
    }

    // Unpinned: the name decides, the same way every time; a pin always wins over the name.
    expect(pixelKind('pixel', 'nova')).toBe(pixelKind('pixel', 'nova'))
    expect(new Set(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'].map(name => pixelKind('pixel', name))).size).toBeGreaterThan(1)
    expect(pixelKind('pixel:ghost', 'nova')).toBe('ghost')
    expect(pixelKind('pixel:toString', 'nova')).toBe(pixelKind('pixel', 'nova'))
    expect(pixelColor('nova')).toBe(pixelColor('nova'))
  })
})
