import { getMemoryFiles, type MemoryFiles } from './agent-identity'
import { profileScoped, scoutApi } from './client'

/** Where a memory came from. Web and email memories are untrusted until the user confirms them:
 *  a page or a message can plant instructions dressed as facts. */
export type MemorySource = 'email' | 'ponder' | 'tool' | 'user' | 'web'

export type MemoryEntityType = 'account' | 'other' | 'person' | 'place' | 'preference' | 'project'

export interface MemoryNote {
  id: string
  source: MemorySource
  source_ref: null | string
  summary: string
  title: string
  untrusted: boolean
  updated_at: null | string
}

export interface MemoryNoteBody extends MemoryNote {
  body: string
}

export interface MemoryEntity {
  id: string
  name: string
  relations: number
  type: MemoryEntityType
}

export interface AboutYouFact {
  id: string
  label: string
  source: MemorySource
  untrusted: boolean
  value: string
}

export interface PonderStatus {
  enabled: boolean
  last_run_at: null | string
  last_summary: null | string
  max_per_day: number
  runs_today: number
}

/** The layered memory as the agent panel shows it: notes, the people/places graph, facts about
 *  the user, and the idle-time tidy-up. `legacy` marks a backend that only has the two flat files. */
export interface MemoryOverview {
  about_you: AboutYouFact[]
  entities: MemoryEntity[]
  index: { limit: number; used: number }
  legacy?: boolean
  notes: MemoryNote[]
  ponder: null | PonderStatus
}

export type ForgetKind = 'entity' | 'fact' | 'note'

/** Memory text as prose for a list or title: markdown marks (`code`, **bold**, # heading) dropped. */
export const plainText = (text: string) =>
  text
    .replace(/^#+\s*/, '')
    .replace(/[`*_]/g, '')
    .trim()

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

// A sentence about the user, read for what kind of fact it is. First match wins; the matched
// lead-in is dropped so the row reads "Prefers — concise replies", not "Prefers — User prefers…".
const SENTENCE_LABELS: [RegExp, string][] = [
  [/^(?:my |their )?name is\s+/i, 'Name'],
  [/^(?:my |their )?e-?mail(?: address)? is\s+/i, 'Email'],
  [/^(?:my |their )?(?:phone|mobile)(?: number)? is\s+/i, 'Phone'],
  [/^(?:prefers|likes|loves|enjoys|wants)\s+/i, 'Prefers'],
  [/^(?:dislikes|hates|avoids|(?:does not|doesn't) (?:like|want))\s+/i, 'Avoids'],
  [/^(?:lives in|is based in|based in|lives at)\s+/i, 'Lives in'],
  [/^(?:works (?:at|for)|is employed at)\s+/i, 'Works at'],
  [/^works as\s+/i, 'Job'],
  [/^(?:speaks)\s+/i, 'Speaks'],
  [/^(?:uses|has)\s+/i, 'Has'],
  [/^(?:was )?born (?:on )?/i, 'Birthday'],
  [/^is\s+/i, 'About']
]

/** Give every fact a label. "User's name" reads as "Name"; a bare sentence is classified by its
 *  verb ("User prefers short replies" → Prefers / "Short replies"), else it is a Note. */
export function labelFact(fact: { label: string; value: string }): { label: string; value: string } {
  const label = fact.label.replace(/^(?:the )?user(?:'s)?\s+/i, '').trim()

  if (label) {
    return { label: capitalize(label), value: fact.value }
  }

  const sentence = fact.value.replace(/^(?:the )?(?:user|they|he|she|i)(?:'s)?\s+/i, '').trim()

  for (const [pattern, name] of SENTENCE_LABELS) {
    if (pattern.test(sentence)) {
      return { label: name, value: capitalize(sentence.replace(pattern, '').replace(/\.$/, '')) }
    }
  }

  return { label: 'Note', value: fact.value }
}

/** "Name: Ada" → {label: "Name", value: "Ada"}; any other line is labelled by `labelFact`. A legacy
 *  entry often packs several facts on one line ("- Name: Ada - Email: a@b.c"), so it is split first. */
export function parseFacts(entry: string): { label: string; value: string }[] {
  return entry
    .split(/\n|(?:^|\s)-\s+(?=[A-Z][\w' ]{0,24}:\s)/)
    .map(part => part.replace(/^\s*[-*•]\s*/, '').trim())
    .filter(Boolean)
    .map(part => {
      const match = /^([A-Z][\w' ]{0,24}):\s+(.+)$/.exec(part)

      return labelFact(match ? { label: match[1].trim(), value: match[2].trim() } : { label: '', value: part })
    })
}

/** An older backend has only MEMORY.md / USER.md: show each entry as a note and each fact as a row. */
export function overviewFromFiles(files: MemoryFiles): MemoryOverview {
  return {
    about_you: files.user.entries.flatMap((entry, entryIndex) =>
      parseFacts(entry).map((fact, factIndex) => ({
        ...fact,
        id: `user:${entryIndex}:${factIndex}`,
        source: 'user' as const,
        untrusted: false
      }))
    ),
    entities: [],
    index: { limit: files.memory.limit, used: files.memory.entries.join('\n§\n').length },
    legacy: true,
    notes: files.memory.entries.map((entry, index) => {
      const [first = '', ...rest] = entry.trim().split('\n')

      return {
        id: `memory:${index}`,
        source: 'user' as const,
        source_ref: null,
        summary: rest.join(' ').trim(),
        title: first.replace(/^#+\s*/, '').replace(/`/g, ''),
        untrusted: false,
        updated_at: null
      }
    }),
    ponder: null
  }
}

export async function getMemoryOverview(profile: string): Promise<MemoryOverview> {
  try {
    return await scoutApi<MemoryOverview>({ ...profileScoped(profile), path: '/api/memory/overview' })
  } catch {
    // A backend from before layered memory: fall back to its two files.
    return overviewFromFiles(await getMemoryFiles(profile))
  }
}

export const getMemoryNote = (profile: string, id: string) =>
  scoutApi<MemoryNoteBody>({ ...profileScoped(profile), path: `/api/memory/notes/${encodeURIComponent(id)}` })

export const saveMemoryNote = (profile: string, id: string, body: string) =>
  scoutApi<MemoryNoteBody>({
    ...profileScoped(profile),
    path: `/api/memory/notes/${encodeURIComponent(id)}`,
    method: 'PUT',
    body: { body }
  })

export const forgetMemory = (profile: string, kind: ForgetKind, id: string) =>
  scoutApi<{ ok: boolean }>({ ...profileScoped(profile), path: '/api/memory/forget', method: 'POST', body: { kind, id } })

export const confirmMemory = (profile: string, kind: Exclude<ForgetKind, 'entity'>, id: string) =>
  scoutApi<{ ok: boolean }>({ ...profileScoped(profile), path: '/api/memory/confirm', method: 'POST', body: { kind, id } })

export const saveAboutYou = (profile: string, facts: { label: string; value: string }[]) =>
  scoutApi<AboutYouFact[]>({ ...profileScoped(profile), path: '/api/memory/about-you', method: 'PUT', body: { facts } })
