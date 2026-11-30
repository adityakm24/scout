import { describe, expect, it } from 'vitest'

import { overviewFromFiles, parseFacts } from './memory'

describe('parseFacts', () => {
  it('splits a packed legacy line into one row per labelled fact', () => {
    expect(parseFacts('- Name: Ada Lovelace - Email: ada@example.com')).toEqual([
      { label: 'Name', value: 'Ada Lovelace' },
      { label: 'Email', value: 'ada@example.com' }
    ])
  })

  it('labels every fact, keeping hyphenated values whole', () => {
    expect(parseFacts('Home: Stoke-on-Trent')).toEqual([{ label: 'Home', value: 'Stoke-on-Trent' }])
    expect(parseFacts("User's name: Ada")).toEqual([{ label: 'Name', value: 'Ada' }])
    expect(parseFacts('User prefers concise, direct communication.')).toEqual([
      { label: 'Prefers', value: 'Concise, direct communication' }
    ])
    expect(parseFacts('Allergic to peanuts - carries an epipen')).toEqual([
      { label: 'Note', value: 'Allergic to peanuts - carries an epipen' }
    ])
  })
})

describe('overviewFromFiles', () => {
  it('shows every legacy memory entry as a note and every user fact as a row, nothing dropped', () => {
    const overview = overviewFromFiles({
      memory: { entries: ['# Zepto\nPick a store first', 'Likes trains'], limit: 2200, updated_at: null },
      user: { entries: ['- Name: Ada - Email: ada@example.com', 'Vegetarian'], limit: 1375, updated_at: null }
    })

    expect(overview.legacy).toBe(true)
    expect(overview.notes.map(note => note.title)).toEqual(['Zepto', 'Likes trains'])
    expect(overview.about_you.map(fact => fact.value)).toEqual(['Ada', 'ada@example.com', 'Vegetarian'])
    expect(overview.about_you.every(fact => fact.label)).toBe(true)
    expect(new Set(overview.about_you.map(fact => fact.id)).size).toBe(overview.about_you.length)
  })
})
