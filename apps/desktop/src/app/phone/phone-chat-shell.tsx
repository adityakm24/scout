import { useStore } from '@nanostores/react'
import { useEffect } from 'react'
import { useLocation } from 'react-router'

import { WiredPane } from '@/app/contrib/context'
import { appViewForPath, routePathname, routeSessionId } from '@/app/routes'
import { findGroupOfPane, type LayoutNode } from '@/components/pane-shell/tree/model'
import { $layoutTree, activateTreePane } from '@/components/pane-shell/tree/store'
import { useContributions } from '@/contrib'
import { ContribBoundary, ContribRender } from '@/contrib/react/boundary'

const PHONE_CHAT_PANE = 'workspace'
const PLUGIN_WORKSPACE_PREFIX = 'plugin-workspace:'

/** The plugin workspace (`host.openWorkspace`: a Bot Mode group chat) that is the active tab beside
 *  the chat, if any. On a desktop it is a tab in the main zone; a phone has one screen, so the
 *  active one takes it. */
export function activePhonePluginWorkspace(tree: LayoutNode | null): null | string {
  const group = tree ? findGroupOfPane(tree, PHONE_CHAT_PANE) : null
  const active = group?.active ?? ''

  return active.startsWith(PLUGIN_WORKSPACE_PREFIX) ? active : null
}

/** Whether a plugin workspace has the phone's screen instead of the chat routes. */
export function usePhoneShowsPluginWorkspace(): boolean {
  const { pathname } = useLocation()
  const tree = useStore($layoutTree)
  const panes = useContributions('panes')
  const activeId = activePhonePluginWorkspace(tree)

  return (
    Boolean(activeId && panes.some(pane => pane.id === activeId && pane.render)) && appViewForPath(pathname) === 'chat'
  )
}

/** Phone chat: one full-width surface — no layout tree, splits, or side panes. The chat routes
 *  stay mounted under a plugin workspace (visibility is not lifecycle), and opening another chat
 *  gives the screen back to them. */
export function PhoneWorkspaceShell() {
  const { pathname } = useLocation()
  const tree = useStore($layoutTree)
  const panes = useContributions('panes')
  const activeId = activePhonePluginWorkspace(tree)
  const workspace = activeId ? panes.find(pane => pane.id === activeId && pane.render) : undefined
  // Pages (Today, Skills, Settings) are routes of their own; a workspace covers only the chat.
  const showWorkspace = Boolean(workspace?.render) && appViewForPath(pathname) === 'chat'
  const sessionId = routeSessionId(routePathname(pathname))
  // Another conversation's route took over: it takes the screen back from the workspace.
  useEffect(() => {
    const current = $layoutTree.get()
    const group = current ? findGroupOfPane(current, PHONE_CHAT_PANE) : null

    if (group && activePhonePluginWorkspace(current)) {
      activateTreePane(group.id, PHONE_CHAT_PANE)
    }
  }, [sessionId])

  return (
    <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-phone-workspace-shell="">
      <div
        className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
        style={showWorkspace ? { display: 'none' } : undefined}
      >
        <WiredPane part="chatRoutes" />
      </div>
      {showWorkspace && workspace?.render ? (
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-phone-plugin-workspace="">
          <ContribBoundary id={workspace.id}>
            <ContribRender render={workspace.render} />
          </ContribBoundary>
        </div>
      ) : null}
    </div>
  )
}
