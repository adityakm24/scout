import type { ReactNode } from 'react'

/**
 * PHONE HOME — what the phone's Chats screen lists, as a contribution area.
 *
 * Core's phone shell owns the screen's chrome (large title, search field, compose button, tab
 * bar) and, with nothing registered, lists the backend's visible sessions. A plugin whose own
 * list is the home on the desktop (Bot Mode's roster) registers here so the phone lists the same
 * thing through the same code instead of a second, phone-only copy of it.
 *
 * First registration wins: the list is one surface, not a stack of them.
 */

export const PHONE_HOME_AREA = 'phone.home'

/** Props handed to a phone-home contribution's `render`. */
export interface PhoneHomeProps {
  /** Call once a row has put its conversation on screen: the phone leaves the list for it. */
  onOpened: () => void
  /** What the user typed in the screen's search field. */
  query: string
}

/** One entry of the compose button's menu ("New bot", "New group"). */
export interface PhoneComposeAction {
  id: string
  label: string
  /** Runs with the list on screen, so a dialog the list owns can open over it. */
  run: () => void
}

/** Props handed to a phone-home contribution's `chatHeader`. */
export interface PhoneChatHeaderProps {
  /** The stored id of the conversation on screen. */
  storedSessionId: string
}

/** Payload of a `phone.home` contribution's `data`. */
export interface PhoneHomeContribution {
  /** Whose conversation is on screen, centred in the phone's chat header, for the conversations
   *  the home owns (a bot's chat). Return `null` to decline: core's own identity header stays. */
  chatHeader?: (props: PhoneChatHeaderProps) => ReactNode
  /** The compose button's menu, read when it opens. Absent or empty: compose starts a new chat. */
  compose?: () => PhoneComposeAction[]
  /** Mounted as a component (hooks are fine) below the search field, inside its scroll view. */
  render: (props: PhoneHomeProps) => ReactNode
}
