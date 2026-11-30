import { describe, expect, it, vi } from 'vitest'

import { latestChatActions } from './latest-actions'
import type { ChatActions } from './types'

function makeChatActions(): ChatActions {
  return {
    onAddContextRef: vi.fn(),
    onAddUrl: vi.fn(),
    onAttachDroppedItems: vi.fn(),
    onAttachImageBlob: vi.fn(),
    onAttachPastedText: vi.fn(),
    onBranchInNewChat: vi.fn(),
    onCancel: vi.fn(),
    onDeleteSelectedSession: vi.fn(),
    onDismissError: vi.fn(),
    onEdit: vi.fn(),
    onPasteClipboardImage: vi.fn(),
    onPickFiles: vi.fn(),
    onPickFolders: vi.fn(),
    onPickImages: vi.fn(),
    onReload: vi.fn(),
    onRemoveAttachment: vi.fn(),
    onRetryResume: vi.fn(),
    onSteer: vi.fn(),
    onSteerHidden: vi.fn(),
    onSubmit: vi.fn(),
    onThreadMessagesChange: vi.fn(),
    onToggleSelectedPin: vi.fn()
  }
}

describe('latestActions adapters', () => {
  it('forwards every present handler — an optional one the adapter forgets never reaches ChatView', () => {
    const actions = makeChatActions()
    const adapted = latestChatActions(actions)

    for (const key of Object.keys(actions) as (keyof ChatActions)[]) {
      expect(typeof adapted[key], key).toBe('function')
    }
  })

  it('dereferences the latest steer handler from a stable actions object', async () => {
    const staleSteer = vi.fn(async () => false)
    const latestSteer = vi.fn(async () => true)
    const actions = makeChatActions()
    actions.onSteer = staleSteer
    const adapted = latestChatActions(actions)

    actions.onSteer = latestSteer

    await expect(adapted.onSteer('continue in selected session')).resolves.toBe(true)
    expect(staleSteer).not.toHaveBeenCalled()
    expect(latestSteer).toHaveBeenCalledWith('continue in selected session')
  })

  // An absent optional handler must stay absent through the adapter. Children
  // gate on PRESENCE, not just invocation: onDismissError renders the dismiss
  // button only when defined, and onBranchInNewChat gates its menu row. Wrapping an undefined field in an arrow function makes it
  // unconditionally truthy, which would paint a dead dismiss button.
  it('leaves absent optional handlers undefined instead of always-truthy wrappers', () => {
    const chat = makeChatActions()
    chat.onDismissError = undefined
    chat.onBranchInNewChat = undefined

    const adaptedChat = latestChatActions(chat)

    expect(adaptedChat.onDismissError).toBeUndefined()
    expect(adaptedChat.onBranchInNewChat).toBeUndefined()
  })

  it('still late-binds a PRESENT optional handler to the latest closure', async () => {
    const staleDismiss = vi.fn()
    const latestDismiss = vi.fn()
    const actions = makeChatActions()
    actions.onDismissError = staleDismiss

    const adapted = latestChatActions(actions)

    actions.onDismissError = latestDismiss

    expect(adapted.onDismissError).toBeTypeOf('function')
    adapted.onDismissError!('msg-1')
    expect(latestDismiss).toHaveBeenCalledWith('msg-1')
    expect(staleDismiss).not.toHaveBeenCalled()
  })
})
