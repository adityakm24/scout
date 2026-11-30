/**
 * The agent panel's "Edit appearance…": the same Edit Profile dialog the roster opens, for the
 * local bot behind the panel's profile, so the character, colour and photo are chosen in one place
 * and the roster, chat header and panel all redraw from the same bot meta.
 */

import type { AgentAppearanceEditorProps, AgentFaceProps } from '@scout/plugin-sdk'
import { isBackfilledFacePng, queryClient, useValue } from '@scout/plugin-sdk'
import { useEffect } from 'react'

import { avatarColor, botAppearance, BotFace } from './avatar'
import { $botMeta, $lastRoster } from './data'
import { EditProfileDialog } from './edit-profile-dialog'
import { botRosterMeta } from './routing'

export function BotAppearanceEditor({ onClose, profile }: AgentAppearanceEditorProps) {
  const roster = useValue($lastRoster)
  const bot = (roster ?? []).find(row => row && !row.ghost && !row.remoteSource && row.name === profile) ?? null

  // No local bot for this profile (roster still loading, or a remote agent): nothing to edit here.
  useEffect(() => {
    if (roster && !bot) {
      onClose()
    }
  }, [bot, onClose, roster])

  return (
    <EditProfileDialog
      bot={bot}
      onClose={() => {
        onClose()
        void queryClient.invalidateQueries({ queryKey: ['scout-bots', 'roster'] })
      }}
      open={Boolean(bot)}
    />
  )
}

/** An agent's face for core's avatars (panel, chat header): the same look the roster draws, read
 *  live from bot meta. A real photo fills the round frame; a character sits inset on its tile. */
export function BotFaceForProfile({ profile }: AgentFaceProps) {
  const roster = useValue($lastRoster)
  const allMeta = useValue($botMeta)
  const bot = (roster ?? []).find(row => row && !row.ghost && !row.remoteSource && row.name === profile) ?? null
  const look = botAppearance(profile, bot ? botRosterMeta(bot, allMeta) : null)

  if (look.image && !isBackfilledFacePng(look.image)) {
    return <img alt="" className="size-full object-cover" draggable={false} src={look.image} />
  }

  return (
    <span className="grid size-[64%] place-items-center [&>*]:size-full! [&>*]:rounded-none!">
      <BotFace color={avatarColor(look.color, profile)} name={profile} shape={look.shape} size={64} />
    </span>
  )
}
