/**
 * The roster rendered as the phone's home list (core's `PHONE_HOME_AREA`). The pane and its rows
 * are the desktop's own; this only tells them they are on a phone: rows read at a thumb's size,
 * and a row that has put its chat on screen hands the screen over to it.
 */

import { createContext, useContext } from 'react'

export interface PhoneRoster {
  /** The opened conversation is on screen: the phone leaves the list for it. */
  onOpened: () => void
}

export const PhoneRosterContext = createContext<null | PhoneRoster>(null)

/** Null on the desktop, where the roster is a side pane and opening a row leaves it in place. */
export function usePhoneRoster(): null | PhoneRoster {
  return useContext(PhoneRosterContext)
}
