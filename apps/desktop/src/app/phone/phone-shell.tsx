import './phone.css'

import { useStore } from '@nanostores/react'
import { atom } from 'nanostores'
import { createElement, type FC, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'

import { AgentPanel } from '@/app/agent-panel'
import { $phoneAgentPanelOpen, closeAgentPanel } from '@/app/agent-panel/open'
import { DASHBOARD_ROUTE } from '@/app/dashboard/nav'
import { openSession } from '@/app/open-session'
import {
  appViewForPath,
  CAPABILITIES_ROUTE,
  navigateToWorkspacePage,
  NEW_CHAT_ROUTE,
  routePathname,
  routeSessionId,
  SETTINGS_ROUTE
} from '@/app/routes'
import { AgentAvatar } from '@/components/chat/agent-avatar'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { useContributions } from '@/contrib'
import { ContribBoundary } from '@/contrib/react/boundary'
import { useI18n } from '@/i18n'
import { sessionTitle } from '@/lib/chat-runtime'
import {
  ChevronLeft,
  Compose,
  MessageCircle,
  MessageCircleFilled,
  Search,
  Settings,
  SettingsFilled,
  Sparkles,
  SparklesFilled,
  Sun,
  SunFilled
} from '@/lib/icons'
import { cn } from '@/lib/utils'
import { startPhoneActivity } from '@/platform/phone-activity'
import { $agentIdentity } from '@/store/agent-identity'
import { $sessions } from '@/store/session'
import type { SessionInfo } from '@/types/scout'

import { usePhoneShowsPluginWorkspace } from './phone-chat-shell'
import {
  PHONE_HOME_AREA,
  type PhoneChatHeaderProps,
  type PhoneHomeContribution,
  type PhoneHomeProps
} from './phone-home'

/** The Chats list sits over the workspace when opened; the phone launches into the conversation. */
export const $phoneChatsOpen = atom(false)

/** The list a plugin registered as the phone's home (Bot Mode's roster), first registration wins;
 *  null leaves core's own session list. */
export function usePhoneHome(): null | { data: PhoneHomeContribution; id: string } {
  const contributions = useContributions(PHONE_HOME_AREA)
  const home = contributions.find(c => typeof (c.data as PhoneHomeContribution | undefined)?.render === 'function')

  return home ? { data: home.data as PhoneHomeContribution, id: home.id } : null
}

/** With a home registered the phone opens on it, once per launch; after that, where the user is
 *  stays theirs. A chat restored from the last launch is not reopened: it comes back from the
 *  stored route alone, without the owner its row would open it with (a Bot Chat resumed that way
 *  answers as the launch profile), so the row is the way back in. */
let homeLaunched = false

function useLaunchIntoHome(hasHome: boolean, pathname: string) {
  useEffect(() => {
    if (!hasHome || homeLaunched) {
      return
    }

    homeLaunched = true

    if (appViewForPath(pathname) === 'chat') {
      $phoneChatsOpen.set(true)
    }
    // Only the moment the home arrives decides; later navigation is the user's.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasHome])
}

/** Settings on a phone: its section list first (the desktop's rail), a section's page after a tap. */
export const $phoneSettingsPage = atom(false)

type TabId = 'capabilities' | 'chats' | 'dashboard' | 'settings'

const TAB_ROUTES: Record<Exclude<TabId, 'chats'>, string> = {
  capabilities: CAPABILITIES_ROUTE,
  dashboard: DASHBOARD_ROUTE,
  settings: SETTINGS_ROUTE
}

function activeTab(pathname: string, chatsOpen: boolean): null | TabId {
  if (chatsOpen) {
    return 'chats'
  }

  const path = routePathname(pathname)

  return (Object.entries(TAB_ROUTES).find(([, route]) => path === route)?.[0] as TabId | undefined) ?? null
}

/** The phone's chrome around the desktop surfaces: the Chats list and the tab bar on top level
 *  screens, a back/compose header inside a conversation. Mounted instead of the titlebar. */
export function PhoneShell() {
  const { pathname } = useLocation()

  useEffect(startPhoneActivity, [])
  const chatsOpen = useStore($phoneChatsOpen)
  const agentPanelOpen = useStore($phoneAgentPanelOpen)
  const inChat = !chatsOpen && appViewForPath(pathname) === 'chat'
  const inSettings = !chatsOpen && routePathname(pathname) === SETTINGS_ROUTE

  useSettingsNavigation(inSettings)
  useLaunchIntoHome(Boolean(usePhoneHome()), pathname)

  return (
    <>
      {agentPanelOpen && <AgentPanel />}
      {chatsOpen && <PhoneChats />}
      {inSettings && <PhoneSettingsHeader />}
      {inChat ? <PhoneChatHeader /> : <PhoneTabBar active={activeTab(pathname, chatsOpen)} />}
    </>
  )
}

/** Which Settings screen shows: a tap on a section in the list opens its page; arriving from
 *  anywhere but the tab (a "Set up" link to one page) opens that page directly. */
function useSettingsNavigation(inSettings: boolean) {
  const page = useStore($phoneSettingsPage)

  // Runs on arrival only: `inSettings` turning true.
  useEffect(() => {
    if (inSettings && !$settingsFromTab.get()) {
      $phoneSettingsPage.set(true)
    }

    $settingsFromTab.set(false)
  }, [inSettings])

  useEffect(() => {
    document.documentElement.dataset.phoneSettings = page ? 'page' : 'list'
  }, [page])

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      const target = (event.target as Element | null)?.closest?.(
        '[data-overlay-rail] [data-overlay-nav-item], [data-overlay-search-result]'
      )

      if (target) {
        $phoneSettingsPage.set(true)
      }
    }

    // Capture phase: the settings window stops clicks from bubbling out of its card.
    document.addEventListener('click', onClick, true)

    return () => document.removeEventListener('click', onClick, true)
  }, [])
}

/** Set by the Settings tab so its arrival opens the section list, not a page. */
const $settingsFromTab = atom(false)

function PhoneSettingsHeader() {
  const { t } = useI18n()
  const page = useStore($phoneSettingsPage)

  return (
    <header className="phone-settings-header" data-slot="phone-settings-header">
      {page ? (
        <button className="phone-back" onClick={() => $phoneSettingsPage.set(false)} type="button">
          <ChevronLeft className="size-7" stroke={2.25} />
          <span>{t.phone.settings}</span>
        </button>
      ) : (
        <h1 className="phone-inline-title">{t.phone.settings}</h1>
      )}
    </header>
  )
}

function useStartChat() {
  const navigate = useNavigate()

  return () => {
    $phoneChatsOpen.set(false)
    navigate(NEW_CHAT_ROUTE)
  }
}

/** The pencil: the home's own menu ("New bot", "New group") when it has one, else a new chat.
 *  A menu entry runs over the list, where the dialog it opens belongs. */
function PhoneCompose() {
  const { t } = useI18n()
  const startChat = useStartChat()
  const actions = usePhoneHome()?.data.compose?.() ?? []

  const button = (onClick?: () => void) => (
    <button aria-label={t.phone.newChat} className="phone-icon-button" onClick={onClick} type="button">
      <Compose className="size-6" stroke={1.75} />
    </button>
  )

  if (!actions.length) {
    return button(startChat)
  }

  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>{button()}</DropdownMenuTrigger>
      {/* Above the Chats screen and the tab bar it floats over. */}
      <DropdownMenuContent align="end" className="z-[80]" data-slot="phone-compose-menu">
        {actions.map(action => (
          <DropdownMenuItem
            key={action.id}
            onSelect={() => {
              closeAgentPanel()
              $phoneChatsOpen.set(true)
              action.run()
            }}
          >
            {action.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function PhoneChatHeader() {
  const { t } = useI18n()
  const { pathname } = useLocation()
  const home = usePhoneHome()
  const storedSessionId = routeSessionId(routePathname(pathname))
  // A plugin workspace on screen (a group chat) carries its own face and name.
  const coveredByWorkspace = usePhoneShowsPluginWorkspace()
  const chatHeader = coveredByWorkspace ? undefined : home?.data.chatHeader

  return (
    <header className="phone-chat-header" data-slot="phone-chat-header">
      <button className="phone-back" onClick={() => $phoneChatsOpen.set(true)} type="button">
        <ChevronLeft className="size-7" stroke={2.25} />
        <span>{t.phone.back}</span>
      </button>
      {chatHeader && home && storedSessionId ? (
        // Empty when the home declines this chat; phone.css then leaves core's identity header up.
        <div className="phone-chat-title" data-phone-chat-title="">
          <ContribBoundary id={home.id} variant="chip">
            <PhoneChatTitle props={{ storedSessionId }} render={chatHeader} />
          </ContribBoundary>
        </div>
      ) : null}
      <PhoneCompose />
    </header>
  )
}

function PhoneChatTitle({
  props,
  render
}: {
  props: PhoneChatHeaderProps
  render: NonNullable<PhoneHomeContribution['chatHeader']>
}) {
  return createElement(render as FC<PhoneChatHeaderProps>, props)
}

const TABS: { filled: typeof MessageCircle; icon: typeof MessageCircle; id: TabId }[] = [
  { filled: MessageCircleFilled, icon: MessageCircle, id: 'chats' },
  { filled: SunFilled, icon: Sun, id: 'dashboard' },
  { filled: SparklesFilled, icon: Sparkles, id: 'capabilities' },
  { filled: SettingsFilled, icon: Settings, id: 'settings' }
]

function PhoneTabBar({ active }: { active: null | TabId }) {
  const { t } = useI18n()
  const navigate = useNavigate()

  const select = (id: TabId) => {
    // The agent sheet belongs to the conversation; another tab never opens under it.
    closeAgentPanel()

    if (id === 'chats') {
      $phoneChatsOpen.set(true)

      return
    }

    $phoneChatsOpen.set(false)

    if (id === 'settings') {
      $settingsFromTab.set(true)
      $phoneSettingsPage.set(false)
      navigate(SETTINGS_ROUTE)
    } else {
      navigateToWorkspacePage(navigate, TAB_ROUTES[id])
    }
  }

  return (
    <nav aria-label={t.phone.chats} className="phone-tab-bar" data-slot="phone-tab-bar">
      {TABS.map(({ filled: Filled, icon: Icon, id }) => {
        const on = active === id

        return (
          <button
            aria-current={on ? 'page' : undefined}
            className={cn('phone-tab', on && 'phone-tab-active')}
            key={id}
            onClick={() => select(id)}
            type="button"
          >
            {on ? <Filled className="size-6.5" /> : <Icon className="size-6.5" stroke={1.6} />}
            <span>{t.phone[id]}</span>
          </button>
        )
      })}
    </nav>
  )
}

const timeOfDay = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' })
const weekday = new Intl.DateTimeFormat(undefined, { weekday: 'long' })
const shortDate = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' })
const yesterday = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

/** Messages-style row time: the time today, then "Yesterday", the weekday this week, a date. */
export function listTime(seconds: number, now = new Date()): string {
  const date = new Date(seconds * 1000)
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const days = Math.floor((startOfToday - date.getTime()) / 86_400_000) + 1

  if (date.getTime() >= startOfToday) {
    return timeOfDay.format(date)
  }

  if (days === 1) {
    const word = yesterday.format(-1, 'day')

    return word.charAt(0).toUpperCase() + word.slice(1)
  }

  return days < 7 ? weekday.format(date) : shortDate.format(date)
}

export function PhoneChats() {
  const { t } = useI18n()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const sessions = useStore($sessions)
  const identity = useStore($agentIdentity)
  const home = usePhoneHome()
  const [query, setQuery] = useState('')
  const openId = routeSessionId(routePathname(pathname))
  // Read when a row reports its open, not when it was tapped: a bot's open has moved the route to
  // its chat by then.
  const currentPath = useRef(pathname)
  currentPath.current = pathname

  // A home row put its conversation on screen. A chat opens on its own route; a plugin workspace (a
  // group chat) covers the chat routes only, so from a page (Today, Skills) step back onto them.
  const onOpened = useCallback(() => {
    $phoneChatsOpen.set(false)

    if (appViewForPath(currentPath.current) !== 'chat') {
      navigate(NEW_CHAT_ROUTE)
    }
  }, [navigate])

  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase()

    return sessions
      .filter(session => !session.archived && !session.hidden)
      .filter(session => !needle || `${session.title ?? ''} ${session.preview ?? ''}`.toLowerCase().includes(needle))
      .sort((a, b) => (b.last_active || b.started_at || 0) - (a.last_active || a.started_at || 0))
  }, [query, sessions])

  const open = (session: SessionInfo) => {
    $phoneChatsOpen.set(false)
    openSession(session.id, navigate)
  }

  return (
    <section aria-label={t.phone.chats} className="phone-chats" data-slot="phone-chats">
      <div className="phone-chats-scroll">
        <div className="phone-chats-toolbar">
          <PhoneCompose />
        </div>
        <h1 className="phone-large-title">{t.phone.chats}</h1>
        <label className="phone-search">
          <Search className="size-4.5 shrink-0" stroke={2} />
          <input
            aria-label={t.phone.searchChats}
            enterKeyHint="search"
            onChange={event => setQuery(event.target.value)}
            placeholder={t.phone.searchChats}
            type="search"
            value={query}
          />
        </label>

        {home ? (
          <ContribBoundary id={home.id}>
            <PhoneHomeList props={{ onOpened, query }} render={home.data.render} />
          </ContribBoundary>
        ) : rows.length === 0 ? (
          <p className="phone-empty">{query.trim() ? t.phone.noMatches : t.phone.noChats}</p>
        ) : (
          <ul className="phone-chat-list">
            {rows.map(session => (
              <ChatRow
                active={session.id === openId}
                avatar={<AgentAvatar className="size-12 text-[1.6rem]" identity={identity} />}
                key={session.id}
                onOpen={() => open(session)}
                session={session}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

/** The contribution mounted as a component: its hooks belong to it, and its identity is the
 *  registered function, so typing in the search field re-renders the list instead of remounting it. */
function PhoneHomeList({ props, render }: { props: PhoneHomeProps; render: PhoneHomeContribution['render'] }) {
  return createElement(render as FC<PhoneHomeProps>, props)
}

const squash = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')

/** The first message under the title, unless the title is just that message cut short. */
export function previewLine(session: Pick<SessionInfo, 'preview' | 'title'>): string {
  // A title is often the first message cut short ("…") or numbered apart from a twin (" #4").
  const title = squash(session.title?.replace(/(…|\s+#\d+)$/u, '') ?? '')
  const preview = session.preview?.trim() ?? ''

  return title && preview && !squash(preview).startsWith(title) ? preview : ''
}

function ChatRow({
  active,
  avatar,
  onOpen,
  session
}: {
  active: boolean
  avatar: ReactNode
  onOpen: () => void
  session: SessionInfo
}) {
  const title = sessionTitle(session)
  const preview = previewLine(session)
  const stamp = session.last_active || session.started_at

  return (
    <li>
      <button className={cn('phone-chat-row', active && 'phone-chat-row-active')} onClick={onOpen} type="button">
        <span aria-hidden="true" className={cn('phone-unread', session.unread && 'phone-unread-on')} />
        {avatar}
        <span className="phone-chat-row-text">
          <span className="phone-chat-row-top">
            <span className="phone-chat-row-title">{title}</span>
            {stamp ? <span className="phone-chat-row-time">{listTime(stamp)}</span> : null}
          </span>
          {preview ? <span className="phone-chat-row-preview">{preview}</span> : null}
        </span>
      </button>
    </li>
  )
}
