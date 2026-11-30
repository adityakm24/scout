/**
 * Which bot Bot Mode's selection follows.
 *
 * #89625 (PR #89637 residual): nanostores' `.listen()` never replays the
 * current value the way `.subscribe()` does, so the focused-owner listener in
 * register() only kept `$selectedBot` current from the moment it was attached.
 * A disable → profile switch → re-enable cycle left `$selectedBot` pointed at
 * whichever bot was active before the plugin was disabled. `bindProfileSync`
 * reseeds from the store's CURRENT value before attaching the listener, so
 * every register() starts in sync.
 */

import { beforeEach, describe, expect, it } from 'vitest'

import { $selectedBot } from './bot-state'
import { bindProfileSync } from './profile-sync'

/** Real nanostores semantics — `get()` plus a NON-replaying `listen()` — so a
 *  regression back to a plain listen() fails honestly instead of being masked
 *  by a mock that assumes the fix. */
function fakeOwnerStore<T>(initial: T) {
  const listeners = new Set<(value: T) => void>()
  let value = initial

  return {
    get: () => value,
    listen: (listener: (value: T) => void) => {
      listeners.add(listener)

      return () => listeners.delete(listener)
    },
    set: (next: T) => {
      value = next
      listeners.forEach(listener => listener(value))
    }
  }
}

beforeEach(() => {
  $selectedBot.set('default')
})

describe('bindProfileSync reseeds, then follows', () => {
  it('resyncs on re-bind after a profile switch made while unbound', () => {
    const profile = fakeOwnerStore('blog-writer')
    const unbind = bindProfileSync(profile)

    expect($selectedBot.get()).toBe('blog-writer')

    unbind() // plugin disabled: listener torn down
    profile.set('researcher') // profile changes while nothing is listening

    bindProfileSync(profile) // plugin re-enabled: register() runs again

    expect($selectedBot.get()).toBe('researcher')
  })

  it('keeps forwarding live profile changes after (re)binding', () => {
    const profile = fakeOwnerStore('default')

    bindProfileSync(profile)
    profile.set('researcher')

    expect($selectedBot.get()).toBe('researcher')
  })

  it('follows a connection change for the same profile name', () => {
    const owner = fakeOwnerStore({ connectionId: 'source-a', profile: 'default' })

    bindProfileSync(owner)

    expect($selectedBot.get()).toBe('source-a::default')

    owner.set({ connectionId: 'source-b', profile: 'default' })

    expect($selectedBot.get()).toBe('source-b::default')
  })

  it('leaves the selection alone when the current value is empty', () => {
    bindProfileSync(fakeOwnerStore(''))

    expect($selectedBot.get()).toBe('default')
  })
})
