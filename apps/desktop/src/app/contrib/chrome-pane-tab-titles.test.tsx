/**
 * Chrome panes register at module import, before `I18nProvider` has fetched `display.language`,
 * so their string `title` is whatever English `translateNow` sampled then. The strip label must
 * come from `tabTitle`, which subscribes to the live locale, and the non-React readers (zone menu
 * rows, drag ghost) from the `tabTitleText` twin.
 */
import type { ReactNode } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import { I18nProvider, setRuntimeI18nLocale } from '@/i18n'

const { registry } = await import('@/contrib/registry')

await import('./controller')

const CHROME_PANES = ['terminal', 'review']

const chrome = (id: string) =>
  registry.getArea('panes').find(c => c.id === id)!.data as {
    tabTitle: () => ReactNode
    tabTitleText: () => string
  }

const inLocale = (id: string, locale: string) =>
  renderToStaticMarkup(
    <I18nProvider configClient={null} initialLocale={locale}>
      {chrome(id).tabTitle()}
    </I18nProvider>
  )

describe('chrome pane tab labels', () => {
  it('follow the live locale, with a string twin for the zone menu and drag ghost', () => {
    const russian = Object.fromEntries(CHROME_PANES.map(id => [id, inLocale(id, 'ru')]))

    for (const id of CHROME_PANES) {
      expect(russian[id]).not.toBe(inLocale(id, 'en'))
    }

    // The twin is read at menu-open / drag-start, so it follows the runtime locale set after
    // registration — not the English `title` sampled at import.
    setRuntimeI18nLocale('ru')

    try {
      for (const id of CHROME_PANES) {
        expect(chrome(id).tabTitleText()).toBe(russian[id])
      }
    } finally {
      setRuntimeI18nLocale('en')
    }
  })
})
