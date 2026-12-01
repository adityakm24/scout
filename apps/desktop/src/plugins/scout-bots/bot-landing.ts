/**
 * Bots mode has no blank "new chat" page. A bot is its one canonical chat, so the center always
 * holds a bot's chat or a group chat; whenever Bots mode would show the empty draft, the selected
 * bot's chat opens instead — the same path as clicking its row.
 *
 * - Landing (app start, or switching back from the Dashboard): anything that is not a bot's own
 *   chat or a group gives way, including a side conversation the window restored from last time.
 * - After landing: a blank draft (⌘N, the palette's New session, closing the last chat) gives way.
 *   A session the user opened on purpose ("Open recent session") is not blank and stays.
 *
 * A failed open is not retried until the center changes, so a bot whose source is down shows its
 * error once instead of looping.
 */

import { useEffect } from 'react'

import type { RosterRow } from './types'

let landed = false
let inFlight = false
let failedOnBlank = false

export interface BotLandingInput {
  /** Bots mode is on screen (not the Dashboard, not a phone's home list). */
  visible: boolean
  /** Roster and persisted selection have both answered. */
  hydrated: boolean
  gatewayUp: boolean
  /** A bot's own chat or a group chat already holds the center. */
  centerTaken: boolean
  /** The center is the empty draft: no session, no group, no bot open claimed. */
  blankCenter: boolean
  /** The selected bot, when its owner is reachable. */
  selected: null | RosterRow
}

/** Decides whether this render should open the selected bot. */
export function shouldLandOnBot(input: BotLandingInput): boolean {
  if (!input.visible) {
    landed = false
    failedOnBlank = false

    return false
  }

  if (inFlight || !input.hydrated || !input.gatewayUp) {
    return false
  }

  if (!landed) {
    if (input.centerTaken) {
      landed = true

      return false
    }

    if (!input.selected) {
      return false
    }

    landed = true

    return true
  }

  if (!input.blankCenter) {
    failedOnBlank = false

    return false
  }

  return Boolean(input.selected) && !failedOnBlank
}

/** Bracket an open this module started: no second open while one is in flight, and a failed one
 *  waits for the center to change before trying again. */
export function noteLandingStarted(): void {
  inFlight = true
}

export function noteLandingSettled(opened: boolean): void {
  inFlight = false
  failedOnBlank = !opened
}

/** Test seam: forget the current landing. */
export function resetBotLanding(): void {
  landed = false
  inFlight = false
  failedOnBlank = false
}

export function useLandOnSelectedBot(input: BotLandingInput, open: (bot: RosterRow) => Promise<boolean>): void {
  const { visible, hydrated, gatewayUp, centerTaken, blankCenter, selected } = input

  useEffect(() => {
    if (!shouldLandOnBot({ visible, hydrated, gatewayUp, centerTaken, blankCenter, selected })) {
      return
    }

    noteLandingStarted()
    open(selected as RosterRow).then(noteLandingSettled, () => noteLandingSettled(false))
    // `open` is the stable module function; the selected row is keyed by identity below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, hydrated, gatewayUp, centerTaken, blankCenter, selected])
}
