/** Follow the focused chat's owner into Bot Mode's selection. */

import { $selectedBot } from './bot-state'

interface ProfileSyncOwnerRow {
  connectionId?: string
  profile?: string
}

/** `$focusedBotOwner`: the SDK atom on newer desktops, the synthesized
 *  profile-only fallback on older ones. */
interface ProfileSyncStore {
  get?: () => ProfileSyncOwnerRow | null | string | undefined
  listen: (listener: (owner: ProfileSyncOwnerRow | null | string | undefined) => void) => () => void
}

/** Keeps $selectedBot in sync with the focused chat's owner profile.
 *  nanostores' `.listen()` never replays the current value the way
 *  `.subscribe()` does, so a disable → profile switch → re-enable sequence
 *  would otherwise leave $selectedBot pointed at whichever bot was active
 *  before the plugin was disabled — reseeding here on every register() call
 *  closes that gap. Connection qualification keeps same-named owners isolated.
 *  Returns the unbind function for ctx.onDispose. */
export function bindProfileSync(ownerStore: ProfileSyncStore) {
  const sync = (owner: ProfileSyncOwnerRow | null | string | undefined) => {
    const profile = typeof owner === 'string' ? owner : owner?.profile

    if (!profile || typeof profile !== 'string') {
      return
    }

    const connectionId = String(typeof owner === 'object' ? owner?.connectionId || '' : '').trim()
    $selectedBot.set(connectionId ? `${connectionId}::${profile}` : profile)
  }

  sync(ownerStore.get?.())

  return ownerStore.listen(sync)
}
