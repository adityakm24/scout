// List-row measurements shared by the row chrome (`chrome.tsx`), light,
// store-free callers (a connection glyph) and the plugin SDK, so a plugin row
// lines up with the app's own rows without pulling nanostores.

/** Fixed leading cell — dot, icon, drag handle. Every row's label starts at the
 *  same left edge because they all reserve this exact box. */
export const SIDEBAR_ROW_LEAD = 'grid size-3.5 shrink-0 place-items-center' as const

// `truncate` is overflow:hidden. `leading-none` (line-height: 1) makes the line
// box equal the em-square, so glyph ink that sticks out — Segoe UI on Windows
// is ~1.33em — gets shaved. 1.35 leaves room; the row still owns its height,
// so the extra leading just centers.
export const SIDEBAR_TRUNCATED_LEADING = 'leading-[1.35]' as const
