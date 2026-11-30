import { useStore } from '@nanostores/react'

import { sendApproval } from '@/components/assistant-ui/tool/approval'
import { Button } from '@/components/ui/button'
import { useI18n } from '@/i18n'
import { botLabelForSession } from '@/store/native-notifications'
import { notifyError } from '@/store/notifications'
import { $approvalRequests, type ApprovalRequest } from '@/store/prompts'
import { getSessionOwnerHints } from '@/store/session'
import { storedSessionIdForRuntimeId } from '@/store/session-states'

/** Which chat a request came from: the stored session, and the bot that owns it when it is one. */
export interface NeedsYouTarget {
  owner: null | { connectionId: string; profile: string }
  storedSessionId: string
}

interface NeedsYouInboxProps {
  /** Open the chat a request came from (the caller knows how to front that bot's chat). */
  onOpen: (target: NeedsYouTarget) => void
}

function targetFor(sessionId: string): NeedsYouTarget {
  const storedSessionId = storedSessionIdForRuntimeId(sessionId) ?? sessionId
  const hints = getSessionOwnerHints(storedSessionId)

  return {
    owner: hints.length === 1 ? { connectionId: hints[0].connectionId, profile: hints[0].profile } : null,
    storedSessionId
  }
}

/**
 * "Needs you": every approval waiting on the user, from every bot, in one list at the top of the
 * bot list. A command can be allowed or denied right here; a purchase never can — it opens the
 * chat so the basket and total are seen before anything is paid. Renders nothing when empty.
 */
export function NeedsYouInbox({ onOpen }: NeedsYouInboxProps) {
  const { t } = useI18n()
  const copy = t.agentPanel.requests

  const approvals = Object.values(useStore($approvalRequests)).filter(
    (request): request is ApprovalRequest => Boolean(request?.sessionId)
  )

  if (!approvals.length) {
    return null
  }

  const answer = (request: ApprovalRequest, choice: 'deny' | 'once') =>
    void sendApproval(request, choice).catch(error => notifyError(error, t.agentPanel.saveFailed))

  return (
    <section
      aria-label={copy.approvals}
      className="mx-2.5 mb-2 flex flex-col gap-1.5 rounded-2xl bg-amber-500/10 p-2 ring-1 ring-amber-500/25"
      data-slot="needs-you-inbox"
    >
      <h3 className="m-0 px-1 text-[0.6875rem] font-semibold text-amber-700 dark:text-amber-300">
        {copy.approvals} · {approvals.length}
      </h3>
      {approvals.map(request => {
        const sessionId = request.sessionId as string
        const who = botLabelForSession(sessionId)

        return (
          <div
            className="flex flex-col gap-1.5 rounded-xl bg-(--ui-bg-elevated,var(--background)) p-2"
            key={`${sessionId}:${request.requestId ?? request.command}`}
          >
            <button
              className="flex min-w-0 flex-col items-start gap-0.5 text-left"
              onClick={() => onOpen(targetFor(sessionId))}
              type="button"
            >
              {who ? <span className="text-[0.75rem] font-semibold text-foreground">{who}</span> : null}
              <span className="line-clamp-2 text-[0.75rem] text-(--ui-text-secondary)">
                {request.description || request.command}
              </span>
            </button>
            {request.order ? (
              <Button className="self-start" onClick={() => onOpen(targetFor(sessionId))} size="sm" variant="secondary">
                {copy.reviewOrder}
              </Button>
            ) : (
              <div className="flex gap-1.5">
                <Button onClick={() => answer(request, 'once')} size="sm">
                  {copy.allow}
                </Button>
                <Button onClick={() => answer(request, 'deny')} size="sm" variant="ghost">
                  {copy.deny}
                </Button>
              </div>
            )}
          </div>
        )
      })}
    </section>
  )
}
