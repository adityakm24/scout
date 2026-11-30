/**
 * What the Persona tab does to memory, over either backend: the layered one (notes, graph,
 * facts — its own endpoints) or an older one that only has MEMORY.md / USER.md, where a note is
 * an entry of the memory file and a fact is a line of the user file.
 */

import { getMemoryFiles, saveMemoryFile } from '@/api/agent-identity'
import {
  type AboutYouFact,
  confirmMemory,
  type ForgetKind,
  forgetMemory,
  getMemoryNote,
  type MemoryNote,
  type MemoryOverview,
  saveAboutYou,
  saveMemoryNote
} from '@/api/memory'

export interface FactDraft {
  label: string
  value: string
}

// "Note" is the panel's word for an unlabelled sentence; it is not written back into the file.
export const factLine = ({ label, value }: FactDraft) =>
  label.trim() && label.trim() !== 'Note' ? `${label.trim()}: ${value.trim()}` : value.trim()

const legacyIndex = (id: string) => Number(id.split(':')[1])

export async function forget(profile: string, overview: MemoryOverview, kind: ForgetKind, id: string): Promise<void> {
  if (!overview.legacy) {
    await forgetMemory(profile, kind, id)

    return
  }

  if (kind === 'note') {
    const files = await getMemoryFiles(profile)
    const drop = legacyIndex(id)
    await saveMemoryFile(
      profile,
      'memory',
      files.memory.entries.filter((_, index) => index !== drop)
    )

    return
  }

  if (kind === 'fact') {
    await saveFacts(
      profile,
      overview,
      overview.about_you.filter(fact => fact.id !== id)
    )
  }
}

export async function confirm(profile: string, kind: 'fact' | 'note', id: string): Promise<void> {
  await confirmMemory(profile, kind, id)
}

/** Replace the facts about the user. Blank rows are dropped. */
export async function saveFacts(
  profile: string,
  overview: MemoryOverview,
  facts: FactDraft[]
): Promise<AboutYouFact[] | null> {
  const kept = facts.filter(fact => fact.value.trim())

  if (!overview.legacy) {
    return saveAboutYou(
      profile,
      kept.map(fact => ({ label: fact.label.trim(), value: fact.value.trim() }))
    )
  }

  await saveMemoryFile(profile, 'user', kept.map(factLine))

  return null
}

/** A note's full text. On an older backend a note is one entry of MEMORY.md, read in place. */
export async function loadNote(profile: string, overview: MemoryOverview, note: MemoryNote): Promise<string> {
  if (!overview.legacy) {
    return (await getMemoryNote(profile, note.id)).body
  }

  const files = await getMemoryFiles(profile)

  return files.memory.entries[legacyIndex(note.id)] ?? ''
}

/** Save a note's text; on an older backend, rewrite that one entry and keep the rest in order. */
export async function saveNote(profile: string, overview: MemoryOverview, note: MemoryNote, body: string): Promise<void> {
  if (!overview.legacy) {
    await saveMemoryNote(profile, note.id, body)

    return
  }

  const files = await getMemoryFiles(profile)
  const at = legacyIndex(note.id)
  await saveMemoryFile(
    profile,
    'memory',
    files.memory.entries.map((entry, index) => (index === at ? body.trim() : entry)).filter(Boolean)
  )
}
