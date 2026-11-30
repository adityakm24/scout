import { createContext, useContext } from 'react'

// The shell's own chrome (pairing, the strip behind the notch and home bar, the status bar) wears
// Scout's default theme, Daybreak (apps/shared/src/theme-presets.ts): white with iMessage blue by
// day, neutral black, grey and white by night. Which one follows the page once it says (the
// `appearance` request, apps/desktop/src/platform/phone.ts), and the phone's own setting before.

export type ShellMode = 'dark' | 'light'

export interface ShellColors {
  accent: string
  accentInk: string
  background: string
  card: string
  red: string
  text: string
  textSecondary: string
  textTertiary: string
}

export const SHELL_COLORS: Record<ShellMode, ShellColors> = {
  light: {
    accent: '#0071e3',
    accentInk: '#ffffff',
    background: '#ffffff',
    card: '#f2f2f4',
    red: '#d93a3f',
    text: '#111216',
    textSecondary: '#6b6e77',
    textTertiary: '#9a9ca3'
  },
  dark: {
    accent: '#f4f4f4',
    accentInk: '#0d0d0d',
    background: '#0d0d0d',
    card: '#1c1c1c',
    red: '#ff453a',
    text: '#ececec',
    textSecondary: '#9b9b9b',
    textTertiary: '#6b6b6b'
  }
}

/** What the page reported about itself: its resolved mode and the colour its screen is painted. */
export interface PageAppearance {
  background?: string
  mode: ShellMode
}

/** The page's report, reduced to what the shell trusts: a known mode, and a CSS colour string the
 *  page computed (`rgb(…)` / `#…`) — anything else keeps the theme's own background. */
export function readPageAppearance(payload: unknown): null | PageAppearance {
  const { background, mode } = (payload ?? {}) as { background?: unknown; mode?: unknown }

  if (mode !== 'dark' && mode !== 'light') {
    return null
  }

  const color =
    typeof background === 'string' && /^(#[0-9a-f]{3,8}|rgba?\([\d.,\s%]+\))$/i.test(background.trim())
      ? background.trim()
      : undefined

  // A transparent page background would let the shell's own colour show anyway.
  return { background: color && !/^rgba\([^)]*,\s*0\)$/i.test(color) ? color : undefined, mode }
}

export const ShellColorsContext = createContext<ShellColors>(SHELL_COLORS.light)

export function useShellColors(): ShellColors {
  return useContext(ShellColorsContext)
}
