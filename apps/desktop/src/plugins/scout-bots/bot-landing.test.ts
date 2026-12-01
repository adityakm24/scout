import { beforeEach, describe, expect, it } from 'vitest'

import {
  type BotLandingInput,
  noteLandingSettled,
  noteLandingStarted,
  resetBotLanding,
  shouldLandOnBot
} from './bot-landing'
import type { RosterRow } from './types'

const scout = { name: 'default' } as RosterRow

const ready = (over: Partial<BotLandingInput> = {}): BotLandingInput => ({
  visible: true,
  hydrated: true,
  gatewayUp: true,
  centerTaken: false,
  blankCenter: true,
  selected: scout,
  ...over
})

const onBotChat = ready({ centerTaken: true, blankCenter: false })
const onSideSession = ready({ blankCenter: false })

describe('Bots mode never shows the blank new-chat page', () => {
  beforeEach(resetBotLanding)

  it('waits for the roster, the selection and the gateway before deciding', () => {
    expect(shouldLandOnBot(ready({ hydrated: false }))).toBe(false)
    expect(shouldLandOnBot(ready({ gatewayUp: false }))).toBe(false)
    expect(shouldLandOnBot(ready({ selected: null }))).toBe(false)
    expect(shouldLandOnBot(ready())).toBe(true)
  })

  it('landing replaces a restored side conversation, but not a bot chat or group', () => {
    expect(shouldLandOnBot(onSideSession)).toBe(true)
    resetBotLanding()
    expect(shouldLandOnBot(onBotChat)).toBe(false)
  })

  it('after landing, a blank draft (⌘N, closing the chat) gives way to the bot', () => {
    expect(shouldLandOnBot(onBotChat)).toBe(false)
    expect(shouldLandOnBot(ready())).toBe(true)
  })

  it('after landing, a session the user opened stays', () => {
    expect(shouldLandOnBot(onBotChat)).toBe(false)
    expect(shouldLandOnBot(onSideSession)).toBe(false)
  })

  it('one open at a time, and a failed open waits for the center to change', () => {
    expect(shouldLandOnBot(ready())).toBe(true)
    noteLandingStarted()
    expect(shouldLandOnBot(ready())).toBe(false)
    noteLandingSettled(false)
    expect(shouldLandOnBot(ready())).toBe(false)
    expect(shouldLandOnBot(onBotChat)).toBe(false)
    expect(shouldLandOnBot(ready())).toBe(true)
  })

  it('leaving Bots mode arms the next landing', () => {
    expect(shouldLandOnBot(onBotChat)).toBe(false)
    expect(shouldLandOnBot(ready({ visible: false }))).toBe(false)
    expect(shouldLandOnBot(onSideSession)).toBe(true)
  })
})
