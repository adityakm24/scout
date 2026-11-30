/**
 * Search across what the bots said, not just their names: as the roster search box fills, every
 * local bot's chats are searched (each bot is its own profile with its own message index) and the
 * hits list under the bots, Messages-style. A hit opens that bot's chat.
 */

import { cn, searchSessions, type SessionSearchResult, useValue } from '@scout/plugin-sdk'
import { useEffect, useRef, useState } from 'react'

import { avatarColor, botAppearance, BotFace } from './avatar'
import { $botMeta } from './data'
import { useBots } from './i18n'
import { displayName } from './labels'
import { usePhoneRoster } from './phone-roster'
import { botRosterMeta } from './routing'
import type { RosterRow } from './types'

const MIN_QUERY = 3
const DEBOUNCE_MS = 300
const PER_BOT = 3
const TOTAL = 12

interface Hit {
  bot: RosterRow
  result: SessionSearchResult
}

/** The FTS snippet marks matches as >>>term<<<; render them bold, everything else as text. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/(>>>[\s\S]*?<<<)/g)

  return (
    <>
      {parts.map((part, index) =>
        part.startsWith('>>>') && part.endsWith('<<<') ? (
          <strong className="font-semibold text-foreground" key={index}>
            {part.slice(3, -3)}
          </strong>
        ) : (
          <span key={index}>{part}</span>
        )
      )}
    </>
  )
}

export function BotMessageSearch({
  onOpen,
  query,
  roster
}: {
  onOpen: (bot: RosterRow) => void
  query: string
  roster: RosterRow[]
}) {
  const b = useBots()
  // The phone's home list reads at iOS size, like the bot rows above these hits.
  const phone = Boolean(usePhoneRoster())
  const allMeta = useValue($botMeta)
  const [hits, setHits] = useState<Hit[]>([])
  const generation = useRef(0)
  const q = query.trim()
  // Remote bots live on other machines' indexes; this searches the ones this backend holds.
  const local = roster.filter(bot => !bot?.ghost && !bot.remoteSource)
  const names = local.map(bot => bot.name).join('\n')

  useEffect(() => {
    const mine = ++generation.current

    if (q.length < MIN_QUERY) {
      setHits([])

      return
    }

    const timer = window.setTimeout(() => {
      void Promise.all(
        local.map(bot =>
          searchSessions(q, bot.name)
            .then(response => (response.results || []).slice(0, PER_BOT).map(result => ({ bot, result })))
            .catch(() => [] as Hit[])
        )
      ).then(perBot => {
        // A newer query owns the list; a slow answer to an old one must not repaint it.
        if (mine === generation.current) {
          setHits(perBot.flat().slice(0, TOTAL))
        }
      })
    }, DEBOUNCE_MS)

    return () => window.clearTimeout(timer)
    // `names` stands in for `local`: same bots, stable identity across roster polls.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, names])

  if (q.length < MIN_QUERY || !hits.length) {
    return null
  }

  return (
    <section className="flex flex-col gap-0.5 px-1.5 pt-2" data-slot="bot-message-search">
      <h3
        className={cn(
          'm-0 px-2 pb-1 font-semibold',
          phone ? 'text-[1.0625rem] text-foreground' : 'text-[0.6875rem] text-(--ui-text-tertiary)'
        )}
      >
        {b.roster.messages}
      </h3>
      {hits.map(({ bot, result }) => {
        const meta = botRosterMeta(bot, allMeta)
        const look = botAppearance(bot.name, meta)

        return (
          <button
            className={cn(
              'flex min-w-0 items-start text-left transition-colors hover:bg-(--chrome-action-hover)',
              phone ? 'gap-3 rounded-xl px-2 py-2 active:bg-(--chrome-action-hover)' : 'gap-2 rounded-lg px-2 py-1.5'
            )}
            key={`${bot.connectionId || ''}:${bot.name}:${result.session_id}:${result.snippet}`}
            onClick={() => onOpen(bot)}
            type="button"
          >
            <span className="mt-0.5 shrink-0">
              <BotFace
                color={avatarColor(look.color, bot.name)}
                name={bot.name}
                shape={look.shape}
                size={phone ? 36 : 22}
              />
            </span>
            <span className="flex min-w-0 flex-col">
              <span
                className={cn('text-foreground', phone ? 'text-[1rem] font-semibold' : 'text-[0.75rem] font-medium')}
              >
                {displayName(bot, meta)}
              </span>
              <span
                className={cn(
                  'line-clamp-2 text-(--ui-text-tertiary)',
                  phone ? 'text-[0.9375rem] leading-snug' : 'text-[0.75rem]'
                )}
              >
                <Snippet text={result.snippet} />
              </span>
            </span>
          </button>
        )
      })}
    </section>
  )
}
