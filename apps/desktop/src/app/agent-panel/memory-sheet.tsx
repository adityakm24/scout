import { useEffect, useMemo, useState } from 'react'

import {
  type MemoryEntity,
  type MemoryEntityType,
  type MemoryNote,
  type MemoryOverview,
  type MemorySource,
  plainText
} from '@/api/memory'
import { Button } from '@/components/ui/button'
import { Codicon } from '@/components/ui/codicon'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { SearchField } from '@/components/ui/search-field'
import { useI18n } from '@/i18n'
import { relativeTime } from '@/lib/time'
import { cn } from '@/lib/utils'
import { notifyError } from '@/store/notifications'

import { confirm, forget, loadNote, saveNote } from './memory-actions'

export const SOURCE_ICON: Record<MemorySource, string> = {
  email: 'mail',
  ponder: 'sparkle',
  tool: 'tools',
  user: 'account',
  web: 'globe'
}

const ENTITY_ICON: Record<MemoryEntityType, string> = {
  account: 'key',
  other: 'circle-outline',
  person: 'person',
  place: 'location',
  preference: 'heart',
  project: 'project'
}

const ENTITY_ORDER: MemoryEntityType[] = ['person', 'place', 'account', 'project', 'preference', 'other']

type SheetTab = 'activity' | 'notes' | 'people'

const when = (iso: null | string) => (iso ? relativeTime(Date.parse(iso)) : '')

const matches = (query: string, ...fields: string[]) =>
  !query || fields.some(field => field.toLowerCase().includes(query.toLowerCase()))

interface MemorySheetProps {
  /** Open straight onto this note (a row tapped on the Memory card). */
  initialNote?: MemoryNote | null
  onChanged: () => void
  onClose: () => void
  overview: MemoryOverview
  profile: string
}

/** Everything the agent has learned, browsable: notes, the people and places it links them to,
 *  and its idle-time tidy-ups. Each memory says where it came from and can be forgotten. */
export function MemorySheet({ initialNote = null, onChanged, onClose, overview, profile }: MemorySheetProps) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const [tab, setTab] = useState<SheetTab>('notes')
  const [query, setQuery] = useState('')
  const [openNote, setOpenNote] = useState<MemoryNote | null>(initialNote)
  const tabs: SheetTab[] = overview.legacy ? ['notes'] : ['notes', 'people', 'activity']

  return (
    <Dialog onOpenChange={open => !open && onClose()} open>
      <DialogContent className="flex max-h-[80vh] max-w-xl flex-col gap-3" data-slot="memory-sheet">
        <DialogHeader className={cn(openNote && 'sr-only')}>
          <DialogTitle>{copy.memory}</DialogTitle>
          <DialogDescription>{copy.memoryCaption}</DialogDescription>
        </DialogHeader>

        {openNote ? (
          <NoteView
            legacyOverview={overview}
            note={openNote}
            onBack={() => setOpenNote(null)}
            onSaved={() => {
              setOpenNote(null)
              onChanged()
            }}
            profile={profile}
          />
        ) : (
          <>
            {tabs.length > 1 && (
              <div
                className="relative grid h-8 grid-cols-3 rounded-full bg-(--daybreak-fill,var(--ui-bg-secondary)) p-0.5"
                role="tablist"
              >
                {tabs.map(id => (
                  <button
                    aria-selected={tab === id}
                    className={cn(
                      'rounded-full text-[0.8125rem] transition-[background-color,color,box-shadow] duration-200',
                      tab === id
                        ? 'bg-(--daybreak-thumb,var(--background)) font-semibold text-foreground shadow-[var(--daybreak-thumb-shadow,0_1px_2px_rgb(0_0_0/0.1))]'
                        : 'font-medium text-(--ui-text-secondary) hover:text-foreground'
                    )}
                    key={id}
                    onClick={() => setTab(id)}
                    role="tab"
                    type="button"
                  >
                    {copy.sheetTabs[id]}
                  </button>
                ))}
              </div>
            )}
            {tab !== 'activity' && (
              <SearchField
                aria-label={copy.searchMemory}
                containerClassName="h-8 w-full rounded-full border-0 bg-(--daybreak-fill,var(--ui-bg-secondary)) px-2.5 opacity-100"
                inputClassName="h-8 w-full text-[0.8125rem]"
                onChange={setQuery}
                placeholder={copy.searchMemory}
                value={query}
              />
            )}
            <div className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1">
              {tab === 'notes' && (
                <NotesList onChanged={onChanged} onOpen={setOpenNote} overview={overview} profile={profile} query={query} />
              )}
              {tab === 'people' && (
                <PeopleList entities={overview.entities} onChanged={onChanged} overview={overview} profile={profile} query={query} />
              )}
              {tab === 'activity' && <PonderPanel overview={overview} />}
            </div>
            {overview.legacy && <p className="m-0 text-xs text-(--ui-text-tertiary)">{copy.legacyHint}</p>}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

/** Forget asks once, in place: the row turns into the question rather than a modal over a modal. */
function useForget(profile: string, overview: MemoryOverview, onChanged: () => void) {
  const { t } = useI18n()
  const [pending, setPending] = useState<null | string>(null)

  const run = async (kind: 'entity' | 'fact' | 'note', id: string) => {
    try {
      await forget(profile, overview, kind, id)
      setPending(null)
      onChanged()
    } catch (error) {
      notifyError(error, t.agentPanel.saveFailed)
    }
  }

  return { pending, run, setPending }
}

function ForgetConfirm({ onCancel, onForget, title }: { onCancel: () => void; onForget: () => void; title: string }) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona

  return (
    <div className="flex flex-col gap-2 rounded-xl bg-(--ui-bg-secondary) p-3" role="alertdialog">
      <span className="text-[0.8125rem] text-foreground">{copy.forgetPrompt(title)}</span>
      <div className="flex gap-1.5">
        <Button onClick={onForget} size="sm" variant="destructive">
          {copy.forget}
        </Button>
        <Button onClick={onCancel} size="sm" variant="ghost">
          {copy.cancel}
        </Button>
      </div>
    </div>
  )
}

function NotesList({
  onChanged,
  onOpen,
  overview,
  profile,
  query
}: {
  onChanged: () => void
  onOpen: (note: MemoryNote) => void
  overview: MemoryOverview
  profile: string
  query: string
}) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const { pending, run, setPending } = useForget(profile, overview, onChanged)
  const notes = overview.notes.filter(note => matches(query, note.title, note.summary))

  if (!overview.notes.length) {
    return <p className="m-0 py-6 text-center text-[0.8125rem] text-(--ui-text-tertiary)">{copy.emptyMemory}</p>
  }

  if (!notes.length) {
    return <p className="m-0 py-6 text-center text-[0.8125rem] text-(--ui-text-tertiary)">{copy.noMatches}</p>
  }

  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0">
      {notes.map(note =>
        pending === note.id ? (
          <li key={note.id}>
            <ForgetConfirm onCancel={() => setPending(null)} onForget={() => void run('note', note.id)} title={note.title} />
          </li>
        ) : (
          <li className="group relative" data-memory-note={note.id} key={note.id}>
            <button
              className="flex w-full items-start gap-3 rounded-xl px-2.5 py-2 text-left transition-colors hover:bg-(--chrome-action-hover)"
              onClick={() => onOpen(note)}
              type="button"
            >
              <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-full bg-(--ui-bg-secondary) text-(--ui-text-secondary)">
                <Codicon name={SOURCE_ICON[note.source]} size="0.875rem" />
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-0.5 pr-16">
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-[0.875rem] font-semibold text-foreground">{plainText(note.title)}</span>
                  {note.untrusted && <UnconfirmedPill />}
                </span>
                <span className="truncate text-[0.8125rem] text-(--ui-text-secondary)">
                  <span className="text-(--ui-text-tertiary)">
                    {[when(note.updated_at), copy.sources[note.source]].filter(Boolean).join(' · ')}
                  </span>
                  {note.summary ? `  ${plainText(note.summary)}` : ''}
                </span>
              </span>
            </button>
            <div className="absolute top-2 right-2 flex gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
              {note.untrusted && !overview.legacy && (
                <Button onClick={() => void confirm(profile, 'note', note.id).then(onChanged)} size="xs" variant="secondary">
                  {copy.keep}
                </Button>
              )}
              <Button onClick={() => setPending(note.id)} size="xs" variant="ghost">
                {copy.forget}
              </Button>
            </div>
          </li>
        )
      )}
    </ul>
  )
}

export function UnconfirmedPill() {
  const { t } = useI18n()
  const copy = t.agentPanel.persona

  return (
    <span
      className="shrink-0 rounded-full bg-amber-500/15 px-1.5 py-px text-[0.625rem] font-semibold text-amber-700 dark:text-amber-300"
      title={copy.unconfirmedHint}
    >
      {copy.unconfirmed}
    </span>
  )
}

function PeopleList({
  entities,
  onChanged,
  overview,
  profile,
  query
}: {
  entities: MemoryEntity[]
  onChanged: () => void
  overview: MemoryOverview
  profile: string
  query: string
}) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const { pending, run, setPending } = useForget(profile, overview, onChanged)

  const groups = useMemo(
    () =>
      ENTITY_ORDER.map(type => ({
        items: entities.filter(entity => entity.type === type && matches(query, entity.name)),
        type
      })).filter(group => group.items.length),
    [entities, query]
  )

  if (!entities.length) {
    return <p className="m-0 py-6 text-center text-[0.8125rem] text-(--ui-text-tertiary)">{copy.emptyPeople}</p>
  }

  if (!groups.length) {
    return <p className="m-0 py-6 text-center text-[0.8125rem] text-(--ui-text-tertiary)">{copy.noMatches}</p>
  }

  return (
    <div className="flex flex-col gap-3">
      {groups.map(group => (
        <section key={group.type}>
          <h4 className="m-0 px-2.5 pb-1 text-[0.6875rem] font-semibold text-(--ui-text-tertiary)">
            {copy.entityTypes[group.type]}
          </h4>
          <ul className="m-0 flex list-none flex-col overflow-hidden rounded-xl bg-(--ui-bg-secondary) p-0">
            {group.items.map(entity =>
              pending === entity.id ? (
                <li className="p-1" key={entity.id}>
                  <ForgetConfirm
                    onCancel={() => setPending(null)}
                    onForget={() => void run('entity', entity.id)}
                    title={entity.name}
                  />
                </li>
              ) : (
                <li
                  className="group flex items-center gap-2.5 border-b border-(--ui-stroke-quaternary) px-3 py-2 last:border-b-0"
                  key={entity.id}
                >
                  <Codicon className="text-(--ui-text-tertiary)" name={ENTITY_ICON[entity.type]} size="0.875rem" />
                  <span className="min-w-0 flex-1 truncate text-[0.8125rem] text-foreground">{entity.name}</span>
                  <span className="text-[0.6875rem] text-(--ui-text-tertiary) group-hover:hidden">
                    {copy.links(entity.relations)}
                  </span>
                  <Button
                    className="hidden group-focus-within:inline-flex group-hover:inline-flex"
                    onClick={() => setPending(entity.id)}
                    size="xs"
                    variant="ghost"
                  >
                    {copy.forget}
                  </Button>
                </li>
              )
            )}
          </ul>
        </section>
      ))}
    </div>
  )
}

function PonderPanel({ overview }: { overview: MemoryOverview }) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const ponder = overview.ponder

  return (
    <div className="flex flex-col gap-3 py-1">
      <p className="m-0 text-[0.8125rem] leading-relaxed text-(--ui-text-secondary)">{copy.ponderBody}</p>
      <div className="flex flex-col gap-1 rounded-xl bg-(--ui-bg-secondary) p-3">
        {!ponder?.enabled ? (
          <span className="text-[0.8125rem] text-(--ui-text-secondary)">{copy.ponderOff}</span>
        ) : ponder.last_run_at ? (
          <>
            <span className="flex items-baseline justify-between gap-2">
              <span className="text-[0.8125rem] font-medium text-foreground">{copy.tidied(when(ponder.last_run_at))}</span>
              <span className="text-[0.6875rem] text-(--ui-text-tertiary)">
                {copy.ponderRuns(ponder.runs_today, ponder.max_per_day)}
              </span>
            </span>
            {ponder.last_summary && (
              <span className="text-xs leading-snug whitespace-pre-line text-(--ui-text-secondary)">
                {ponder.last_summary}
              </span>
            )}
          </>
        ) : (
          <span className="text-[0.8125rem] text-(--ui-text-secondary)">{copy.ponderNever}</span>
        )}
      </div>
    </div>
  )
}

const longDate = (iso: null | string) =>
  iso ? new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long', year: 'numeric' }).format(Date.parse(iso)) : ''

/** One note, the way Notes shows it: a quiet date line, then the text itself to read. Edit turns
 *  that same text into the editor in place, so the note is never shown twice. */
function NoteView({
  legacyOverview,
  note,
  onBack,
  onSaved,
  profile
}: {
  legacyOverview: MemoryOverview
  note: MemoryNote
  onBack: () => void
  onSaved: () => void
  profile: string
}) {
  const { t } = useI18n()
  const copy = t.agentPanel.persona
  const [body, setBody] = useState<null | string>(null)
  const [initial, setInitial] = useState('')
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let live = true
    void loadNote(profile, legacyOverview, note)
      .then(text => {
        if (live) {
          setBody(text)
          setInitial(text)
        }
      })
      .catch(error => notifyError(error, t.agentPanel.saveFailed))

    return () => {
      live = false
    }
  }, [legacyOverview, note, profile, t.agentPanel.saveFailed])

  const finish = async () => {
    if (body === null || body.trim() === initial.trim()) {
      setEditing(false)

      return
    }

    setSaving(true)

    try {
      await saveNote(profile, legacyOverview, note, body)
      setInitial(body)
      setEditing(false)
      onSaved()
    } catch (error) {
      notifyError(error, t.agentPanel.saveFailed)
    } finally {
      setSaving(false)
    }
  }

  const cancel = () => {
    setBody(initial)
    setEditing(false)
  }

  // A note whose title is just its own first line reads as one text; only a real title stands apart.
  const text = body ?? ''
  const showTitle = Boolean(note.title.trim()) && !text.trim().replace(/^#+\s*/, '').startsWith(note.title.trim())

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-slot="memory-note">
      {/* pr-8 keeps Edit clear of the sheet's close button in the corner. */}
      <div className="flex items-center justify-between pr-8 pb-3">
        <button
          className="-ml-1 flex items-center gap-0.5 rounded-md px-1 py-0.5 text-[0.875rem] text-(--ui-accent) hover:opacity-80"
          onClick={editing ? cancel : onBack}
          type="button"
        >
          {editing ? (
            copy.cancel
          ) : (
            <>
              <Codicon name="chevron-left" size="0.875rem" />
              {copy.memory}
            </>
          )}
        </button>
        <Button
          className="rounded-full px-3"
          disabled={body === null || saving}
          loading={saving}
          onClick={() => (editing ? void finish() : setEditing(true))}
          size="sm"
          variant={editing ? 'default' : 'ghost'}
        >
          {editing ? copy.done : copy.edit}
        </Button>
      </div>

      <div className="flex items-center justify-center gap-1.5 pb-1 text-[0.75rem] text-(--ui-text-tertiary)">
        <Codicon name={SOURCE_ICON[note.source]} size="0.75rem" />
        <span>{[longDate(note.updated_at), copy.sources[note.source]].filter(Boolean).join(' · ')}</span>
        {note.untrusted && <UnconfirmedPill />}
      </div>
      {note.source_ref && (
        <p className="m-0 truncate text-center text-[0.75rem] text-(--ui-text-tertiary)">{note.source_ref}</p>
      )}

      <div className="mt-4 min-h-0 flex-1 overflow-y-auto">
        {showTitle && !editing && (
          <h3 className="m-0 pb-2 text-[1.0625rem] leading-snug font-semibold text-foreground">{note.title}</h3>
        )}
        {body === null ? (
          <div aria-hidden className="flex flex-col gap-2">
            <span className="h-3.5 w-11/12 animate-pulse rounded bg-(--ui-bg-secondary)" />
            <span className="h-3.5 w-3/4 animate-pulse rounded bg-(--ui-bg-secondary)" />
          </div>
        ) : editing ? (
          <textarea
            aria-label={note.title || copy.memory}
            autoFocus
            className="block min-h-56 w-full resize-none border-0 bg-transparent p-0 text-[0.9375rem] leading-relaxed text-foreground outline-none"
            onChange={event => setBody(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
                void finish()
              } else if (event.key === 'Escape') {
                event.stopPropagation()
                cancel()
              }
            }}
            value={text}
          />
        ) : (
          <p className="m-0 text-[0.9375rem] leading-relaxed whitespace-pre-wrap text-foreground">{text}</p>
        )}
      </div>
    </div>
  )
}
