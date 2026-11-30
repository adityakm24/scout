/**
 * A bot's live status, read the way Grok Bot and Messages show it: a badge on the avatar's corner
 * and a short line in place of the preview. One resolver (`botStatus`) so the badge and the line
 * can never disagree.
 */

import { $sessionDotStateById, cn, type SessionDotState, Tip, useValue } from '@scout/plugin-sdk'

import { useBots } from './i18n'

export type BotStatus = 'blocked' | 'idle' | 'unread' | 'waiting' | 'working'

/** Precedence: a failure the user must look at, then a question waiting on them, then live work,
 *  then an unread reply. */
export function botStatus(dot: SessionDotState | undefined, blocked: boolean): BotStatus {
  if (blocked) {
    return 'blocked'
  }

  if (dot === 'needs-input') {
    return 'waiting'
  }

  if (dot === 'working' || dot === 'stalled' || dot === 'background') {
    return 'working'
  }

  return dot === 'unread' ? 'unread' : 'idle'
}

export function useBotStatus(storedSessionId: null | string, blocked: boolean): BotStatus {
  const dots = useValue($sessionDotStateById)

  return botStatus(storedSessionId ? dots[storedSessionId] : undefined, blocked)
}

const BADGE: Record<Exclude<BotStatus, 'idle'>, { className: string; glyph: string }> = {
  blocked: { className: 'bg-red-500 text-white', glyph: '!' },
  waiting: { className: 'bg-amber-500 text-white', glyph: '?' },
  working: { className: 'bg-(--ui-accent) animate-pulse', glyph: '' },
  unread: { className: 'bg-(--ui-accent)', glyph: '' }
}

/** The corner badge. Ringed in the surface colour so it reads as sitting ON the avatar. */
export function BotStatusBadge({ status, className }: { className?: string; status: BotStatus }) {
  const b = useBots()

  if (status === 'idle') {
    return null
  }

  const badge = BADGE[status]
  const label = botStatusLabel(status, b.roster)

  return (
    <Tip label={label}>
      <span
        aria-label={label}
        className={cn(
          'absolute -right-0.5 -bottom-0.5 grid min-w-3.5 place-items-center rounded-full px-0.5 text-[0.5625rem] leading-3.5 font-bold ring-2 ring-(--ui-sidebar-surface-background,var(--background))',
          badge.glyph ? 'h-3.5' : 'size-3',
          badge.className,
          className
        )}
        data-bot-status={status}
        role="status"
      >
        {badge.glyph}
      </span>
    </Tip>
  )
}

interface StatusCopy {
  statusBlocked: string
  statusUnread: string
  statusWaiting: string
  statusWorking: string
}

export function botStatusLabel(status: Exclude<BotStatus, 'idle'>, copy: StatusCopy): string {
  return {
    blocked: copy.statusBlocked,
    unread: copy.statusUnread,
    waiting: copy.statusWaiting,
    working: copy.statusWorking
  }[status]
}
