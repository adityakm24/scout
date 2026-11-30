import type { ReactNode } from 'react'

/**
 * AGENT APPEARANCE — who can edit how an agent looks.
 *
 * Core's agent panel can change the photo, but an agent's drawn character and colour belong to
 * whoever draws them (Bot Mode keeps them in its bot meta and renders the roster from it). So the
 * panel offers "Edit appearance" only when something has registered here, and mounts that
 * contribution's editor for the profile, and draws every agent avatar through its `renderFace` when
 * given. The first registration wins: an appearance has one owner.
 */

export const AGENT_APPEARANCE_AREA = 'agent.appearance'

export interface AgentAppearanceEditorProps {
  onClose: () => void
  /** The profile whose agent is being edited. */
  profile: string
}

export interface AgentFaceProps {
  profile: string
}

export interface AgentAppearanceContribution {
  /** The editor, mounted while open. Call `onClose` when it is dismissed or saved. */
  render: (props: AgentAppearanceEditorProps) => ReactNode
  /** The agent's face, drawn live from the same look the owner's own lists use, so the panel and
   *  chat header never lag a pick. Fills its (round) box: a character inset, a photo edge to edge. */
  renderFace?: (props: AgentFaceProps) => ReactNode
}
