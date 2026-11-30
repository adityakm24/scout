import type * as React from 'react'

import { DisclosureCaret } from '@/components/ui/disclosure-caret'
import { cn } from '@/lib/utils'

import { SIDEBAR_ROW_LEAD } from './row-geometry'

// Shared, content-agnostic list chrome: section meta, date dividers and the
// fixed row lead. The capabilities catalog and the plugin SDK compose these
// so their rows line up with each other.

/** The muted slot beside a section label (loading glyph, status hint). */
export function SidebarSectionMeta({ children }: { children: React.ReactNode }) {
  return <span className="shrink-0 text-[0.6875rem] font-medium text-(--ui-text-quaternary)">{children}</span>
}

/**
 * Chronological date-bucket separator ("Yesterday" / "Last week" / "June") for
 * the session list. Caption-shaped — a small label plus a hairline — so it
 * groups sessions by recency without adding a level of indentation. When
 * `toggle` is set the whole caption collapses the sessions beneath it, same
 * gesture as a repo header (the hover caret is the tell).
 */
export function SidebarDateDivider({
  action,
  className,
  label,
  toggle,
  ...props
}: React.ComponentProps<'div'> & {
  action?: React.ReactNode
  label: string
  toggle?: { ariaLabel: string; onToggle: () => void; open: boolean }
}) {
  const caption = <span className="shrink-0 text-[0.6875rem] font-semibold text-(--ui-text-quaternary)">{label}</span>

  // The hover "+" floats over the rule's end instead of reserving its width, so at rest the rule
  // runs to the same right edge as the session times below it; it makes room when the "+" shows.
  const rule = (
    <span
      aria-hidden="true"
      className={cn(
        'h-px min-w-4 flex-1 bg-(--ui-stroke-tertiary)',
        action && 'transition-[margin] group-focus-within/workspace:mr-6 group-hover/workspace:mr-6'
      )}
    />
  )

  return (
    // group/workspace: a divider heads a group the same way a repo header does,
    // so it borrows the header's hover-revealed "+" verbatim.
    <div
      className={cn('group/workspace relative flex select-none items-center gap-2 px-2 pb-0.5 pt-2', className)}
      {...props}
    >
      {toggle ? (
        <button
          aria-expanded={toggle.open}
          aria-label={toggle.ariaLabel}
          className="flex min-w-0 flex-1 items-center gap-2 bg-transparent text-left"
          onClick={toggle.onToggle}
          type="button"
        >
          {caption}
          <DisclosureCaret
            className="text-(--ui-text-tertiary) opacity-0 transition group-hover/workspace:opacity-100"
            open={toggle.open}
          />
          {rule}
        </button>
      ) : (
        <>
          {caption}
          {rule}
        </>
      )}
      {action && <div className="absolute bottom-0.5 right-2 top-2 flex items-center">{action}</div>}
    </div>
  )
}

/** Fixed leading column (dot, icon, drag handle). */
export function SidebarRowLead({ className, ...props }: React.ComponentProps<'span'>) {
  return <span className={cn(SIDEBAR_ROW_LEAD, className)} {...props} />
}
