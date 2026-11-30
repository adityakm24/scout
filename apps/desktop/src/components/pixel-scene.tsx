/**
 * A small pixel landscape for a pixel bot to stand in: sky, sun and drifting clouds by day; moon
 * and twinkling stars at night (follows the app's dark class). Decorative only.
 */

import type * as React from 'react'

import { cn } from '@/lib/utils'

const W = 64
const H = 28

interface Palette {
  far: string
  grass: string
  grassTop: string
  sky: [string, string, string]
}

const DAY: Palette = {
  sky: ['#9fd3ff', '#bfe2ff', '#dcf0ff'],
  far: '#b6e39a',
  grass: '#58c24a',
  grassTop: '#7fd96a'
}

const NIGHT: Palette = {
  sky: ['#171a3d', '#21265a', '#2e3574'],
  far: '#2f5b4b',
  grass: '#2f7a45',
  grassTop: '#3f9a57'
}

// Cloud and star layouts are fixed, so the scene is identical on every render (and in rasters).
const CLOUDS = [
  { x: 6, y: 4, w: 9 },
  { x: 34, y: 7, w: 7 },
  { x: 50, y: 3, w: 6 }
]

const STARS = [
  [5, 3],
  [12, 8],
  [19, 2],
  [27, 6],
  [38, 3],
  [44, 9],
  [57, 5],
  [61, 10],
  [31, 11]
]

const KEYFRAMES =
  '@keyframes scout-scene-drift{from{transform:translateX(-3px)}to{transform:translateX(3px)}}' +
  '@keyframes scout-scene-twinkle{0%,100%{opacity:1}50%{opacity:.25}}' +
  '@media (prefers-reduced-motion:reduce){[data-scene-anim]{animation:none!important}}'

function Cloud({ x, y, w }: { w: number; x: number; y: number }) {
  return (
    <g>
      <rect fill="#ffffff" height={2} width={w} x={x} y={y + 1} />
      <rect fill="#ffffff" height={1} width={w - 4} x={x + 2} y={y} />
      <rect fill="#e9f4ff" height={1} width={w - 2} x={x + 1} y={y + 3} />
    </g>
  )
}

/** Rolling far hills and a stepped grass line, drawn as runs of whole pixels. */
function Ground({ palette }: { palette: Palette }) {
  const hills = [20, 19, 19, 18, 18, 18, 19, 20, 20, 19, 18, 17, 17, 17, 18, 19, 20, 20, 21, 20, 19, 19]
  const step = W / hills.length

  return (
    <g>
      {hills.map((top, i) => (
        <rect fill={palette.far} height={H - top} key={i} width={step + 0.05} x={i * step} y={top} />
      ))}
      <rect fill={palette.grassTop} height={1} width={W} x={0} y={22} />
      <rect fill={palette.grass} height={H - 23} width={W} x={0} y={23} />
      {[3, 11, 18, 26, 41, 49, 58].map(x => (
        <rect fill={palette.grassTop} height={1} key={x} width={1} x={x} y={21} />
      ))}
    </g>
  )
}

function Sky({ palette }: { palette: Palette }) {
  return (
    <g>
      <rect fill={palette.sky[0]} height={8} width={W} x={0} y={0} />
      <rect fill={palette.sky[1]} height={7} width={W} x={0} y={8} />
      <rect fill={palette.sky[2]} height={H - 15} width={W} x={0} y={15} />
    </g>
  )
}

interface PixelSceneProps extends React.ComponentProps<'div'> {
  /** What stands on the grass, centred (a PixelBot or any avatar). */
  children?: React.ReactNode
}

export function PixelScene({ children, className, ...props }: PixelSceneProps) {
  const art = (night: boolean) => {
    const palette = night ? NIGHT : DAY

    return (
      <svg
        aria-hidden
        className={cn('absolute inset-0 size-full', night ? 'hidden dark:block' : 'dark:hidden')}
        preserveAspectRatio="xMidYMax slice"
        shapeRendering="crispEdges"
        viewBox={`0 0 ${W} ${H}`}
      >
        <style>{KEYFRAMES}</style>
        <Sky palette={palette} />
        {night ? (
          <>
            {STARS.map(([x, y], i) => (
              <rect
                data-scene-anim="1"
                fill="#fffbe6"
                height={0.6}
                key={`${x}.${y}`}
                style={{ animation: `scout-scene-twinkle ${2.2 + (i % 4) * 0.7}s ${i * 0.4}s infinite` }}
                width={0.6}
                x={x}
                y={y}
              />
            ))}
            <rect fill="#f4efcf" height={4} width={2} x={53} y={2} />
            <rect fill="#f4efcf" height={2} width={4} x={52} y={3} />
            <rect fill="#ddd6ae" height={1} width={1} x={54} y={4} />
          </>
        ) : (
          <>
            <rect fill="#ffd84a" height={5} width={5} x={53} y={2} />
            <rect fill="#ffe98a" height={3} width={3} x={54} y={3} />
            <g data-scene-anim="1" style={{ animation: 'scout-scene-drift 9s steps(6) infinite alternate' }}>
              {CLOUDS.map(cloud => (
                <Cloud key={cloud.x} {...cloud} />
              ))}
            </g>
          </>
        )}
        <Ground palette={palette} />
      </svg>
    )
  }

  return (
    <div
      className={cn('relative isolate overflow-hidden rounded-3xl', className)}
      data-slot="pixel-scene"
      {...props}
    >
      {art(false)}
      {art(true)}
      {children ? (
        <div className="absolute inset-x-0 bottom-[18%] z-10 flex justify-center">{children}</div>
      ) : null}
    </div>
  )
}
