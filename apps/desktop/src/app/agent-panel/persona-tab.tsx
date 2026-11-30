import { useStore } from '@nanostores/react'
import { useCallback, useEffect, useState } from 'react'

import { describeAgent, saveAgentSoul } from '@/api/agent-identity'
import { getMemoryOverview, labelFact, type MemoryNote, type MemoryOverview, parseFacts, plainText } from '@/api/memory'
import { Codicon } from '@/components/ui/codicon'
import { useI18n } from '@/i18n'
import { relativeTime } from '@/lib/time'
import { $activeGatewayProfile } from '@/store/profile'

import { saveFacts } from './memory-actions'
import { MemorySheet, SOURCE_ICON, UnconfirmedPill } from './memory-sheet'
import { AboutYouEditor, InstructionsEditor } from './persona-editors'

type Open = 'instructions' | 'memory' | 'user' | null

const PREVIEW_NOTES = 3
const PREVIEW_FACTS = 4

/** The opening of the instructions as prose: markdown marks stripped, first two sentences. */
export function instructionsPreview(text: string): string {
  const prose = text
    .split('\n')
    .map(line => line.replace(/^\s*(#+|[-*•]|\d+\.)\s*/, '').trim())
    .filter(Boolean)
    .join(' ')
    .replace(/[*_`]/g, '')

  return (prose.match(/[^.!?]+[.!?]+/g) ?? [prose]).slice(0, 2).join('').trim()
}

interface PersonaState {
  instructions: null | string
  memory: MemoryOverview | null
}

function Card({
  children,
  icon,
  id,
  meta,
  onOpen,
  subtitle,
  title
}: {
  children: React.ReactNode
  icon: string
  id: Exclude<Open, null>
  meta?: string
  onOpen: () => void
  subtitle: string
  title: string
}) {
  // A card, not one big button: its header opens the editor (and is the keyboard target), the whole
  // surface opens it on click, and rows inside (a memory note) can be buttons of their own.
  return (
    <div
      className="scout-stagger group flex w-full cursor-pointer flex-col gap-2.5 rounded-2xl bg-(--ui-bg-elevated) p-3.5 text-left shadow-[0_0_0_0.5px_var(--ui-stroke-tertiary),0_1px_2px_rgb(0_0_0/0.04)] transition-[background-color,box-shadow] duration-200 hover:shadow-[0_0_0_0.5px_var(--ui-stroke-secondary),0_6px_18px_-8px_rgb(0_0_0/0.25)]"
      data-persona-row={id}
      onClick={onOpen}
    >
      <button className="flex w-full items-center gap-3 text-left" type="button">
        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-(--ui-bg-secondary) text-(--ui-text-secondary)">
          <Codicon name={icon} size="0.9375rem" />
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="text-[0.875rem] font-semibold text-foreground">{title}</span>
          <span className="truncate text-[0.6875rem] text-(--ui-text-tertiary)">{subtitle}</span>
        </span>
        {meta && <span className="shrink-0 text-[0.6875rem] text-(--ui-text-tertiary)">{meta}</span>}
        <Codicon className="shrink-0 text-(--ui-text-quaternary)" name="chevron-right" size="0.75rem" />
      </button>
      <div className="flex w-full flex-col pl-11">{children}</div>
    </div>
  )
}

const Muted = ({ children }: { children: React.ReactNode }) => (
  <span className="text-xs leading-snug text-(--ui-text-tertiary)">{children}</span>
)

/** Who the agent is and what it has learned. Instructions are its standing brief; Memory is the
 *  layered store (notes, people and places, idle-time tidy-ups); About you is a contact card. */
export function PersonaTab() {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const profile = useStore($activeGatewayProfile)
  const [state, setState] = useState<PersonaState>({ instructions: null, memory: null })
  const [open, setOpen] = useState<Open>(null)
  const [openNote, setOpenNote] = useState<MemoryNote | null>(null)

  const load = useCallback(() => {
    let live = true
    void Promise.all([describeAgent(profile).catch(() => null), getMemoryOverview(profile).catch(() => null)]).then(
      ([agent, memory]) => {
        if (live) {
          setState({ instructions: agent?.soul ?? null, memory })
        }
      }
    )

    return () => {
      live = false
    }
  }, [profile])

  useEffect(load, [load])

  const memory = state.memory
  const notes = memory?.notes ?? []
  // Every row gets a label, even a fact saved as a bare sentence.
  // A saved line can pack several facts ("- Name: … - Email: …"); each becomes its own row.
  const facts = (memory?.about_you ?? []).flatMap(fact =>
    fact.label
      ? [{ ...fact, ...labelFact(fact) }]
      : parseFacts(fact.value).map((part, index) => ({ ...fact, ...part, id: `${fact.id}:${index}` }))
  )
  const ponder = memory?.ponder

  const memoryMeta = memory
    ? [copy.notesCount(notes.length), memory.entities.length ? copy.entitiesCount(memory.entities.length) : null]
        .filter(Boolean)
        .join(' · ')
    : undefined

  const memorySubtitle =
    ponder?.enabled && ponder.last_run_at ? copy.tidied(relativeTime(Date.parse(ponder.last_run_at))) : copy.learning

  return (
    <div className="flex flex-col gap-2.5 p-4" data-slot="agent-persona">
      <Card
        icon="book"
        id="instructions"
        onOpen={() => setOpen('instructions')}
        subtitle={copy.instructionsCaption}
        title={copy.instructions}
      >
        <span className="line-clamp-3 text-xs leading-snug text-(--ui-text-secondary)">
          {instructionsPreview(state.instructions ?? '') || <Muted>{copy.never}</Muted>}
        </span>
      </Card>

      <Card
        icon="lightbulb"
        id="memory"
        meta={memoryMeta}
        onOpen={() => setOpen('memory')}
        subtitle={memorySubtitle}
        title={copy.memory}
      >
        {notes.length ? (
          <span className="flex flex-col gap-1.5">
            {notes.slice(0, PREVIEW_NOTES).map(note => (
              <button
                className="-mx-1.5 flex min-w-0 items-center gap-2 rounded-lg px-1.5 py-0.5 text-left hover:bg-(--chrome-action-hover)"
                key={note.id}
                onClick={event => {
                  event.stopPropagation()
                  setOpenNote(note)
                  setOpen('memory')
                }}
                type="button"
              >
                <Codicon
                  className="shrink-0 text-(--ui-text-tertiary)"
                  name={SOURCE_ICON[note.source]}
                  size="0.75rem"
                />
                <span className="truncate text-xs text-(--ui-text-secondary)">{plainText(note.title)}</span>
                {note.untrusted && <UnconfirmedPill />}
              </button>
            ))}
            {notes.length > PREVIEW_NOTES && <Muted>{copy.showAll(notes.length)}</Muted>}
          </span>
        ) : (
          <Muted>{copy.emptyMemory}</Muted>
        )}
      </Card>

      <Card icon="account" id="user" onOpen={() => setOpen('user')} subtitle={copy.userCaption} title={copy.user}>
        {facts.length ? (
          <span className="flex flex-col">
            {facts.slice(0, PREVIEW_FACTS).map(fact => (
              <span
                className="flex min-w-0 items-baseline gap-3 border-b border-(--ui-stroke-quaternary) py-1 last:border-b-0"
                key={fact.id}
              >
                {fact.label && (
                  <span className="w-20 shrink-0 truncate text-xs text-(--ui-text-tertiary)">{fact.label}</span>
                )}
                <span className="min-w-0 flex-1 truncate text-xs text-foreground">{fact.value}</span>
                {fact.untrusted && <UnconfirmedPill />}
              </span>
            ))}
            {facts.length > PREVIEW_FACTS && (
              <span className="pt-1">
                <Muted>{copy.showAll(facts.length)}</Muted>
              </span>
            )}
          </span>
        ) : (
          <Muted>{copy.emptyUser}</Muted>
        )}
      </Card>

      {open === 'instructions' && state.instructions !== null && (
        <InstructionsEditor
          initial={state.instructions}
          onClose={() => setOpen(null)}
          onSave={async instructions => {
            await saveAgentSoul(profile, instructions)
            setState(current => ({ ...current, instructions }))
          }}
        />
      )}
      {open === 'memory' && memory && (
        <MemorySheet
          initialNote={openNote}
          onChanged={load}
          onClose={() => {
            setOpen(null)
            setOpenNote(null)
          }}
          overview={memory}
          profile={profile}
        />
      )}
      {open === 'user' && memory && (
        <AboutYouEditor
          initial={facts.map(({ label, value }) => ({ label, value }))}
          onClose={() => setOpen(null)}
          onSave={async drafts => {
            try {
              await saveFacts(profile, memory, drafts)
            } finally {
              load()
            }
          }}
        />
      )}
    </div>
  )
}

