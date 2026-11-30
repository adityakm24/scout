import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { BrowserScreenStatus } from '@/api/browser-screen'

const api = vi.hoisted(() => ({
  getBrowserScreen: vi.fn<() => Promise<BrowserScreenStatus>>(),
  // A pending ticket keeps the view on "Connecting…": nothing here opens a socket.
  observeBrowserScreen: vi.fn(() => new Promise(() => {})),
  setBrowserScreenControl: vi.fn(),
  viewerHash: vi.fn(async () => 'hash')
}))

vi.mock('@/api/browser-screen', () => api)

import { ComputerTab } from './computer-tab'

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

const status = (access: BrowserScreenStatus['access']): BrowserScreenStatus => ({
  access,
  lease: { holder: 'agent', viewer_hash: null },
  page: { title: 'Release notes', url: 'https://example.com/notes' },
  running: true
})

async function mount(access: BrowserScreenStatus['access']) {
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  api.getBrowserScreen.mockResolvedValue(status(access))
  render(<ComputerTab />)
  await act(async () => {})
}

describe('computer access levels', () => {
  it('Status shows what the bot is doing as text and never asks for the live view', async () => {
    await mount('status')

    expect(screen.getByText('Browsing Release notes')).toBeTruthy()
    expect(screen.queryByRole('img')).toBeNull()
    expect(api.observeBrowserScreen).not.toHaveBeenCalled()
  })

  it('Preview streams the screen but offers no way to take control', async () => {
    await mount('preview')
    expect(api.observeBrowserScreen).toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Open' }))

    expect(screen.getByText('View only')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Take control' })).toBeNull()
  })
})
