/**
 * Whose chat this is, at the top of a bot's chat on a phone: the bot's face, its name, and what it
 * is doing — Messages' contact header. Core's header knows only the active profile's identity,
 * and a Bot Chat belongs to another profile; this claims exactly the bot whose canonical chat is
 * on screen (registry row or compression tip) and declines everything else.
 */

import { cn, isBackfilledFacePng, useValue } from '@scout/plugin-sdk'

import { avatarColor, botAppearance, BotFace } from './avatar'
import { botStatusLabel, useBotStatus } from './bot-status'
import { isCanonicalChatOnScreen } from './canonical-chat'
import { $botMeta, $lastRoster, useRoster } from './data'
import { useBots } from './i18n'
import { displayName } from './labels'
import { botRosterMeta } from './routing'
import { botCanonicalSessionId } from './row-helpers'

export function BotPhoneChatHeader({ storedSessionId }: { storedSessionId: string }) {
  const b = useBots()
  // The roster query, not the pane's published snapshot: on a phone the pane is mounted only while
  // the list is on screen, and a chat restored at launch is read before it ever was.
  const { data } = useRoster()
  const lastRoster = useValue($lastRoster)
  const roster = Array.isArray(data?.profiles) ? data.profiles : lastRoster
  const allMeta = useValue($botMeta)
  const bot = (Array.isArray(roster) ? roster : []).find(row => isCanonicalChatOnScreen(row, storedSessionId))
  const status = useBotStatus(bot ? botCanonicalSessionId(bot) : null, false)

  if (!bot) {
    return null
  }

  const meta = botRosterMeta(bot, allMeta)
  const { color, image, shape } = botAppearance(bot.name, meta)
  const photo = image && !isBackfilledFacePng(image) ? image : null
  const line = status === 'waiting' || status === 'working' ? botStatusLabel(status, b.roster) : ''

  return (
    <span className="flex min-w-0 flex-col items-center gap-0.5" data-bot-chat-header={bot.name}>
      <BotFace
        color={avatarColor(color, bot.name)}
        image={photo}
        mood={status === 'working' ? 'work' : 'idle'}
        name={bot.name}
        shape={shape}
        size={40}
      />
      <span className="max-w-[60vw] truncate rounded-full bg-(--ui-bg-tertiary) px-3 py-0.5 text-[0.8125rem] font-medium text-foreground">
        {displayName(bot, meta)}
      </span>
      <span
        aria-live="polite"
        className={cn(
          'h-3.5 text-[0.6875rem] leading-3.5',
          status === 'waiting' ? 'text-amber-600 dark:text-amber-300' : 'text-(--ui-text-tertiary)'
        )}
      >
        {line}
      </span>
    </span>
  )
}
