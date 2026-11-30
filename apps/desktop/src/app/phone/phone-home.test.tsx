/**
 * The phone's Chats screen lists whatever registered itself as the phone's home (Bot Mode's
 * roster), so the bots-first desktop and the phone list the same thing through the same code. With
 * nothing registered it lists the backend's sessions. Either way, the list hands over the screen
 * only when a conversation has been put on it.
 */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it } from 'vitest'

import { registry } from '@/contrib/registry'
import { $sessions } from '@/store/session'
import type { SessionInfo } from '@/types/scout'

import { PHONE_HOME_AREA, type PhoneHomeProps } from './phone-home'
import { $phoneChatsOpen, PhoneChats } from './phone-shell'

const rawSession = { id: 's-raw', title: 'A raw session', started_at: 1, ended_at: null } as unknown as SessionInfo

afterEach(() => {
  cleanup()
  $sessions.set([])
  $phoneChatsOpen.set(false)
})

describe('the phone home list', () => {
  it('shows the registered home in place of the session list, with the search, and leaves when it opens', () => {
    $sessions.set([rawSession])
    $phoneChatsOpen.set(true)

    const view = render(
      <MemoryRouter>
        <PhoneChats />
      </MemoryRouter>
    )

    // Nothing registered: core's own list.
    expect(screen.getByText('A raw session')).toBeTruthy()

    const dispose = registry.register({
      area: PHONE_HOME_AREA,
      data: {
        render: ({ onOpened, query }: PhoneHomeProps) => (
          <button onClick={onOpened} type="button">{`bots for “${query}”`}</button>
        )
      },
      id: 'test-home'
    })

    try {
      view.rerender(
        <MemoryRouter>
          <PhoneChats />
        </MemoryRouter>
      )
      expect(screen.queryByText('A raw session')).toBeNull()

      fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'mail' } })
      expect($phoneChatsOpen.get()).toBe(true)

      act(() => fireEvent.click(screen.getByText('bots for “mail”')))
      expect($phoneChatsOpen.get()).toBe(false)
    } finally {
      dispose()
    }
  })
})
