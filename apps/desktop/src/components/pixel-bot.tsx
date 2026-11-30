/**
 * Pixel bots: small 12x12 sprite characters (Bot Mode avatars and the agent's own face), one silhouette per kind, shaded from the bot's
 * colour, with eyes that blink on their own clock and a hop while the bot works.
 *
 * Shape strings: 'pixel' (the bot's name picks the silhouette, so every bot looks different
 * without anyone choosing) and 'pixel:<kind>' (pinned). Animation is plain CSS inside the SVG,
 * so it needs no frame loop and stops under prefers-reduced-motion.
 */

/** What the character is doing: idle blinks, think glances aside, work hops. */
export type PixelMood = 'idle' | 'think' | 'work'

// Legend: B body · L highlight · D shade · A accent · M mouth · E eye. Every sprite is 12x12 and
// puts its eyes in columns 3 and 8, so a bot keeps its gaze when it switches silhouette.
const SPRITES = {
  cat: [
    '............',
    '.B........B.',
    '.BB......BB.',
    '.BBBBBBBBBB.',
    'BBLBBBBBBBBB',
    'BLBBBBBBBBBB',
    'BBBEBBBBEBBB',
    'BBBEBBBBEBBB',
    'BBBBBMMBBBBB',
    'BBBBBBBBBBBB',
    '.DDDDDDDDDD.',
    '..D.D..D.D..'
  ],
  robot: [
    '.....AA.....',
    '.....DD.....',
    '...BBBBBB...',
    '..BLLBBBBB..',
    '.BLBBBBBBBB.',
    'DBBEBBBBEBBD',
    'DBBEBBBBEBBD',
    '.BBBBBBBBBB.',
    '.BBBMMMMBBB.',
    '.BBBBBBBBBB.',
    '..DDDDDDDD..',
    '..DD....DD..'
  ],
  imp: [
    '.A........A.',
    '.AA......AA.',
    '..BBBBBBBB..',
    '.BLBBBBBBBB.',
    'BLBBBBBBBBBB',
    'BBBEBBBBEBBB',
    'BBBEBBBBEBBB',
    'BBBBBBBBBBBB',
    'BBBBBMMBBBBB',
    '.BBBBBBBBBB.',
    '..DDDDDDDD..',
    '..D......D..'
  ],
  sprout: [
    '......AA....',
    '.....AAA....',
    '....AA......',
    '.....D......',
    '...BBBBBB...',
    '..BLBBBBBB..',
    '.BLBBBBBBBB.',
    '.BBEBBBBEBB.',
    '.BBEBBBBEBB.',
    '.BBBBMMBBBB.',
    '..BBBBBBBB..',
    '...DDDDDD...'
  ],
  ghost: [
    '....BBBB....',
    '..BLLBBBBB..',
    '.BLBBBBBBBB.',
    '.BBBBBBBBBB.',
    'BBBEBBBBEBBB',
    'BBBEBBBBEBBB',
    'BBBBBBBBBBBB',
    'BBBBBMMBBBBB',
    'BBBBBBBBBBBB',
    'BBBBBBBBBBBB',
    'BDDBBDDBBDDB',
    'B..BB..BB..B'
  ],
  bunny: [
    '..BB....BB..',
    '..BA....AB..',
    '..BA....AB..',
    '..BB....BB..',
    '.BBBBBBBBBB.',
    'BBLBBBBBBBBB',
    'BBBEBBBBEBBB',
    'BBBEBBBBEBBB',
    'BBBBBMMBBBBB',
    '.BBBBBBBBBB.',
    '..DDDDDDDD..',
    '..DD....DD..'
  ],
  royal: [
    '.A..A..A..A.',
    '.AAAAAAAAAA.',
    '.BBBBBBBBBB.',
    'BBLBBBBBBBBB',
    'BLBBBBBBBBBB',
    'BBBEBBBBEBBB',
    'BBBEBBBBEBBB',
    'BBBBBBBBBBBB',
    'BBBBMMMMBBBB',
    '.BBBBBBBBBB.',
    '..DDDDDDDD..',
    '..D......D..'
  ],
  screen: [
    '..A......A..',
    '...D....D...',
    '....D..D....',
    '.DDDDDDDDDD.',
    '.DBBBBBBBBD.',
    '.DBLBBBBBBD.',
    '.DBEBBBBEBD.',
    '.DBEBBBBEBD.',
    '.DBBBMMBBBD.',
    '.DDDDDDDDDD.',
    '..D......D..',
    '..D......D..'
  ],
  octo: [
    '...BBBBBB...',
    '..BLLBBBBB..',
    '.BLBBBBBBBB.',
    '.BBBBBBBBBB.',
    '.BBEBBBBEBB.',
    '.BBEBBBBEBB.',
    '.BBBBMMBBBB.',
    '.BBBBBBBBBB.',
    '.BBBBBBBBBB.',
    '.B.BB..BB.B.',
    '.B.B....B.B.',
    'D..D....D..D'
  ],
  slime: [
    '............',
    '............',
    '.....BB.....',
    '....BLBB....',
    '...BLBBBB...',
    '..BBBBBBBB..',
    '.BBEBBBBEBB.',
    '.BBEBBBBEBB.',
    'BBBBBMMBBBBB',
    'BBBBBBBBBBBB',
    'BBBBBBBBBBBB',
    '.DDDDDDDDDD.'
  ]
} satisfies Record<string, readonly string[]>

export type PixelKind = keyof typeof SPRITES

export const PIXEL_KINDS = Object.keys(SPRITES) as PixelKind[]

// Accent pixels (antenna tip, crown, leaf, inner ears). `null` shades the body instead.
const KIND_ACCENT: Record<PixelKind, null | string> = {
  bunny: '#ffb8cf',
  cat: null,
  ghost: null,
  imp: null,
  octo: null,
  robot: '#ff5a5f',
  royal: '#ffc933',
  screen: '#ffc933',
  slime: null,
  sprout: '#3fcf6e'
}

/** Bright, distinct body colours that read on both light and dark chrome. */
export const PIXEL_PALETTE = [
  '#7c5cff',
  '#3b6cff',
  '#22a6f2',
  '#16b8a6',
  '#2fb35f',
  '#f5a623',
  '#ff7a3d',
  '#ff4f7b',
  '#e04fd8',
  '#8a94a6'
]

function hash(text: string) {
  let h = 2166136261

  for (const ch of text) {
    h ^= ch.charCodeAt(0)
    h = Math.imul(h, 16777619)
  }

  return h >>> 0
}

export function isPixelShape(shape: null | string | undefined) {
  return shape === 'pixel' || (typeof shape === 'string' && shape.startsWith('pixel:'))
}

/** The silhouette a pixel shape string draws: the pinned kind, else the one the name hashes to. */
export function pixelKind(shape: null | string | undefined, name: string): PixelKind {
  const pinned = typeof shape === 'string' ? shape.slice('pixel:'.length) : ''

  if (Object.hasOwn(SPRITES, pinned)) {
    return pinned as PixelKind
  }

  return PIXEL_KINDS[hash(name || 'agent') % PIXEL_KINDS.length]
}

export function pixelShapeString(kind: '' | PixelKind) {
  return kind ? `pixel:${kind}` : 'pixel'
}

/** The body colour a pixel bot wears when nobody picked one. Seeded apart from the silhouette
 *  so two bots with the same shape still differ. */
export function pixelColor(name: string) {
  return PIXEL_PALETTE[hash(`${name || 'agent'}#color`) % PIXEL_PALETTE.length]
}

function mix(color: string, toward: string, amount: number) {
  const hex = /^#[0-9a-f]{6}$/i.test(color) ? color : null

  if (!hex) {
    // A picked swatch can be any CSS colour (the classic swatches are hsl()).
    return `color-mix(in srgb, ${color} ${Math.round((1 - amount) * 100)}%, ${toward})`
  }

  const parse = (value: string) => {
    const n = parseInt(value.slice(1), 16)

    return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
  }

  const a = parse(hex)
  const b = parse(toward)
  const out = a.map((c, i) => Math.round(c + (b[i] - c) * amount))

  return `#${out.map(c => c.toString(16).padStart(2, '0')).join('')}`
}

function isDark(hex: string) {
  const n = parseInt(hex.replace('#', '').slice(0, 6), 16)

  if (Number.isNaN(n)) {
    return false
  }

  return 0.2126 * ((n >> 16) & 255) + 0.7152 * ((n >> 8) & 255) + 0.0722 * (n & 255) < 90
}

interface Cell {
  fill: string
  x: number
  y: number
}

/** One rect per horizontal run of a colour, so a sprite is ~40 rects instead of ~110. */
function runs(rows: readonly string[], pick: (ch: string) => null | string): Cell[][] {
  return rows.map((row, y) => {
    const out: Cell[] = []

    for (let x = 0; x < row.length; x++) {
      const fill = pick(row[x])

      if (fill) {
        out.push({ fill, x, y })
      }
    }

    return out
  })
}

function rects(rows: Cell[][]) {
  const out: { fill: string; w: number; x: number; y: number }[] = []

  for (const row of rows) {
    for (const cell of row) {
      const last = out.at(-1)

      if (last && last.y === cell.y && last.fill === cell.fill && last.x + last.w === cell.x) {
        last.w += 1
      } else {
        out.push({ fill: cell.fill, w: 1, x: cell.x, y: cell.y })
      }
    }
  }

  return out
}

const KEYFRAMES =
  '@keyframes scout-px-blink{0%,92%,100%{transform:scaleY(1)}95%{transform:scaleY(.12)}}' +
  '@keyframes scout-px-hop{0%,100%{transform:translateY(0)}50%{transform:translateY(-1px)}}' +
  '@keyframes scout-px-look{0%,40%,100%{transform:translateX(0)}50%,90%{transform:translateX(1px)}}' +
  '@media (prefers-reduced-motion:reduce){[data-px-anim]{animation:none!important}}'

interface PixelBotProps {
  color: string
  mood?: PixelMood
  name: string
  shape: string
  /** Pixels, or a CSS length such as '100%' to fill the parent. */
  size: number | string
}

/** A pixel character. Tagged data-bot-face so the roster's PNG backfill can rasterize it. */
export function PixelBot({ shape, color, name, size, mood = 'idle' }: PixelBotProps) {
  const kind = pixelKind(shape, name)
  const rows = SPRITES[kind]
  const accent = KIND_ACCENT[kind] ?? mix(color, '#000000', 0.35)

  const fills: Record<string, string> = {
    A: accent,
    B: color,
    D: mix(color, '#000000', 0.28),
    L: mix(color, '#ffffff', 0.42),
    M: mix(color, '#000000', 0.45)
  }

  const body = rects(runs(rows, ch => fills[ch] ?? null))
  const eyeFill = isDark(color) ? '#f4f1ea' : '#15161a'
  const eyes = rects(runs(rows, ch => (ch === 'E' ? eyeFill : null)))
  // Each bot blinks on its own offset so a roster of them never blinks in unison.
  const delay = `-${(hash(name) % 4700) / 1000}s`
  const working = mood === 'work'
  const thinking = mood === 'think'

  return (
    <svg
      aria-hidden
      className="block overflow-visible"
      data-bot-face={name}
      data-hb-mood={mood}
      data-px-kind={kind}
      height={size}
      shapeRendering="crispEdges"
      viewBox="0 -1 12 13"
      width={size}
    >
      <style>{KEYFRAMES}</style>
      <g
        data-px-anim={working ? '1' : undefined}
        style={working ? { animation: 'scout-px-hop .5s steps(2, jump-none) infinite' } : undefined}
      >
        {body.map(r => (
          <rect height={1} key={`${r.x}.${r.y}`} style={{ fill: r.fill }} width={r.w} x={r.x} y={r.y} />
        ))}
        <g
          data-px-anim="1"
          style={{
            animation: thinking ? 'scout-px-look 2.4s steps(1) infinite' : `scout-px-blink 4.7s ${delay} infinite`,
            transformBox: 'fill-box',
            transformOrigin: 'center'
          }}
        >
          {eyes.map(r => (
            <rect fill={r.fill} height={1} key={`e${r.x}.${r.y}`} width={r.w} x={r.x} y={r.y} />
          ))}
        </g>
      </g>
    </svg>
  )
}
