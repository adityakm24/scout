import {
  Button,
  cn,
  Codicon,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  SearchField,
  Tip
} from '@scout/plugin-sdk'

import { botSourceStatus } from './data'
import type { useBots } from './i18n'
import { setActivityToasts } from './roster-actions'
import { GatewayKindGlyph } from './roster-sections'
import type { rosterGatewayOptions } from './roster-sections'
import type { RosterActivityFilter, RosterKindFilter, RosterRow } from './types'

interface renderRosterToolbarProps {
  b: ReturnType<typeof useBots>
  activityToasts: boolean
  activeSourceRoster: RosterRow[]
  /** Full multi-source roster — the New Group Chat gate counts the same
   *  selectable set the dialog seats (bots from every registered connection). */
  roster: RosterRow[]
  setCreateOpen: (value: boolean) => void
  setGroupCreateOpen: (value: boolean) => void
  setSectionDialog: (
    value: null | { bot?: RosterRow; mode: 'create' } | { id: string; mode: 'rename'; name: string }
  ) => void
  showRosterTools: boolean
  showRosterSearch: boolean
  showRosterFilters: boolean
  query: string
  setQuery: (value: string) => void
  activeFilterCount: number
  gatewayOptions: ReturnType<typeof rosterGatewayOptions>
  rowKindFilter: RosterKindFilter
  setRowKindFilter: (value: RosterKindFilter) => void
  activityFilter: RosterActivityFilter
  setActivityFilter: (value: RosterActivityFilter) => void
  gatewayFilter: string
  setGatewayFilter: (value: string) => void
}

/** A Mac menu row: the checkmark sits in a leading column so every label lines up, ticked or not. */
function Checked({ checked }: { checked: boolean }) {
  return (
    <span aria-hidden className="grid w-4 shrink-0 place-items-center">
      {checked ? <Codicon name="check" /> : null}
    </span>
  )
}

export function renderRosterToolbar({
  b,
  activityToasts,
  activeSourceRoster,
  roster,
  setCreateOpen,
  setGroupCreateOpen,
  setSectionDialog,
  showRosterTools,
  showRosterSearch,
  showRosterFilters,
  query,
  setQuery,
  activeFilterCount,
  gatewayOptions,
  rowKindFilter,
  setRowKindFilter,
  activityFilter,
  setActivityFilter,
  gatewayFilter,
  setGatewayFilter
}: renderRosterToolbarProps) {
  // One Messages-style row: search, a ⋯ menu for filters and notifications, and compose.
  return (
    <div className="flex items-center gap-1.5 px-2 pt-2.5 pb-2">
      {/* A macOS sidebar search field: a capsule at the system fill, full contrast while typed in. */}
      <SearchField
        aria-label={b.roster.search}
        containerClassName="h-8 min-w-0 flex-1 gap-1.5 rounded-full border-0 bg-(--daybreak-fill,var(--ui-bg-secondary)) px-2.5 opacity-100 transition-colors hover:bg-(--daybreak-fill-hover,var(--ui-bg-secondary)) focus-within:ring-2 focus-within:ring-(--ui-accent)/25"
        inputClassName="h-8 w-full text-[0.8125rem] placeholder:text-(--ui-text-tertiary)"
        onChange={setQuery}
        placeholder={b.roster.searchPlaceholder}
        value={query}
      />
      <DropdownMenu>
        <Tip label={activeFilterCount ? `More (${activeFilterCount} filters on)` : 'More'}>
          <DropdownMenuTrigger asChild>
            <Button
              aria-label={activeFilterCount ? `More, ${activeFilterCount} filters on` : 'More'}
              className={cn(
                'size-8 shrink-0 rounded-full text-(--ui-text-secondary) hover:bg-(--daybreak-fill,var(--chrome-action-hover)) hover:text-foreground',
                activeFilterCount && 'text-(--ui-accent)'
              )}
              size="icon-xs"
              variant="ghost"
            >
              <Codicon name="ellipsis" />
            </Button>
          </DropdownMenuTrigger>
        </Tip>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => setActivityToasts(!activityToasts)}>
            <Checked checked={activityToasts} />
            <span className="min-w-0 flex-1">Activity alerts</span>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
                {(
                  [
                    ['all', b.roster.botsAndGroups],
                    ['bots', b.roster.botsOnly],
                    ['groups', b.roster.groupsOnly]
                  ] as [RosterKindFilter, string][]
                ).map(([value, label]) => (
                  <DropdownMenuItem key={`kind:${value}`} onSelect={() => setRowKindFilter(value)}>
                    <Checked checked={rowKindFilter === value} />
                    <span className="min-w-0 flex-1">{label}</span>
                  </DropdownMenuItem>
                ))}
                <DropdownMenuSeparator />
                {(
                  [
                    ['all', b.roster.anyActivity],
                    ['active', b.roster.activeNow],
                    ['recent', b.roster.recentlyActive],
                    ['older', b.roster.older]
                  ] as [RosterActivityFilter, string][]
                ).map(([value, label]) => (
                  <DropdownMenuItem key={`activity:${value}`} onSelect={() => setActivityFilter(value)}>
                    <Checked checked={activityFilter === value} />
                    <span className="min-w-0 flex-1">{label}</span>
                  </DropdownMenuItem>
                ))}
                {gatewayOptions.length > 1 ? <DropdownMenuSeparator /> : null}
                {gatewayOptions.length > 1 ? (
                  <DropdownMenuItem onSelect={() => setGatewayFilter('all')}>
                    <Checked checked={gatewayFilter === 'all'} />
                    <span className="min-w-0 flex-1">All gateways</span>
                  </DropdownMenuItem>
                ) : null}
                {gatewayOptions.length > 1
                  ? gatewayOptions.map(option => {
                      const status = botSourceStatus({
                        sourceError: option.error,
                        sourceReachable: option.reachable
                      })

                      return (
                        <DropdownMenuItem
                          key={option.connectionId}
                          onSelect={() => setGatewayFilter(option.connectionId)}
                        >
                          <Checked checked={gatewayFilter === option.connectionId} />
                          <GatewayKindGlyph
                            className={cn(!status.available && 'text-amber-600 dark:text-amber-300')}
                            kind={option.kind}
                          />
                          <span className="min-w-0 flex-1 truncate">{option.label || option.connectionId}</span>
                          <span className="text-[0.625rem] tabular-nums text-(--ui-text-quaternary)">
                            {option.count}
                          </span>
                        </DropdownMenuItem>
                      )
                    })
                  : []}
                {activeFilterCount ? <DropdownMenuSeparator /> : null}
                {activeFilterCount ? (
                  <DropdownMenuItem
                    onSelect={() => {
                      setRowKindFilter('all')
                      setActivityFilter('all')
                      setGatewayFilter('all')
                    }}
                  >
                    <Checked checked={false} />
                    {b.roster.clearFilters}
                  </DropdownMenuItem>
                ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      <DropdownMenu>
        <Tip label="New…">
          <DropdownMenuTrigger asChild>
            <Button
              aria-label={b.roster.newBotOrGroup}
              className="size-8 shrink-0 rounded-full text-(--ui-text-secondary) hover:bg-(--daybreak-fill,var(--chrome-action-hover)) hover:text-foreground"
              size="icon-xs"
              variant="ghost"
            >
              <Codicon name="edit" />
            </Button>
          </DropdownMenuTrigger>
        </Tip>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => setCreateOpen(true)}>
            <Codicon className="mr-1.5" name="hubot" />
            {b.bot.newTitle}
          </DropdownMenuItem>
          {/* Same selectable set as CreateGroupChatDialog: one local bot plus a
              remote-connection bot is a valid room (#101543). */}
          <DropdownMenuItem
            disabled={roster.filter(bot => !bot?.ghost).length < 2}
            onSelect={() => setGroupCreateOpen(true)}
          >
            <Codicon className="mr-1.5" name="organization" />
            {b.group.newTitle}
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => setSectionDialog({ mode: 'create' })}>
            <Codicon className="mr-1.5" name="new-folder" />
            {b.sections.newSection}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}
