import type * as React from 'react'
import { useMemo } from 'react'

import { PixelBot, pixelColor } from '@/components/pixel-bot'
import { useContributions } from '@/contrib'
import { ContribBoundary, ContribRender } from '@/contrib/react/boundary'
import { AGENT_APPEARANCE_AREA, type AgentAppearanceContribution } from '@/lib/agent-appearance'
import { isBackfilledFacePng } from '@/lib/avatar-file'
import { cn } from '@/lib/utils'
import { agentDisplayName, type AgentIdentity } from '@/store/agent-identity'

interface AgentAvatarProps extends React.ComponentProps<'span'> {
  identity: Pick<AgentIdentity, 'avatar' | 'name'> & Partial<Pick<AgentIdentity, 'profile'>>
}

/** The agent's photo, or its pixel character when it has none (the same one Bot Mode draws for an
 *  uncustomized profile). Size comes from `className`. */
export function AgentAvatar({ className, identity, ...props }: AgentAvatarProps) {
  const name = agentDisplayName(identity)
  const profile = identity.profile || 'default'
  // A drawn character (Bot Mode's 160px snapshot of it) sits inset on a tinted tile like the
  // built-in one; only a real photo fills the frame edge to edge.
  const photo = Boolean(identity.avatar && !isBackfilledFacePng(identity.avatar))
  // Whoever owns agents' looks (Bot Mode) draws the face live, so a new pick shows here at once
  // instead of waiting for the stored snapshot to be re-pushed and re-read.
  const owner = useContributions(AGENT_APPEARANCE_AREA)[0] as
    | { data?: AgentAppearanceContribution; id: string }
    | undefined
  const renderFace = owner?.data?.renderFace
  const drawFace = useMemo(() => (renderFace ? () => renderFace({ profile }) : null), [renderFace, profile])

  return (
    <span
      aria-hidden="true"
      className={cn(
        'grid shrink-0 select-none place-items-center overflow-hidden rounded-full font-semibold text-white',
        // A photo is the avatar itself: a gradient behind it shows through transparent margins
        // as a lopsided ring.
        (!photo || drawFace) && 'bg-(--ui-bg-secondary)',
        className
      )}
      data-slot="agent-avatar"
      {...props}
    >
      {drawFace && owner ? (
        <ContribBoundary id={owner.id}>
          <ContribRender render={drawFace} />
        </ContribBoundary>
      ) : photo ? (
        <img alt="" className="size-full object-cover" draggable={false} src={identity.avatar ?? undefined} />
      ) : identity.avatar ? (
        <img
          alt={name}
          className="size-[64%] object-contain [image-rendering:pixelated]"
          draggable={false}
          src={identity.avatar}
        />
      ) : (
        <span aria-label={name} className="grid size-[64%] place-items-center">
          <PixelBot
            color={profile === 'default' ? '#7c5cff' : pixelColor(profile)}
            name={profile}
            shape={profile === 'default' ? 'pixel:cat' : 'pixel'}
            size="100%"
          />
        </span>
      )}
    </span>
  )
}
