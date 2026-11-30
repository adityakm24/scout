import type { ComponentProps } from 'react'

import { PixelBot } from '@/components/pixel-bot'
import { cn } from '@/lib/utils'

interface LoaderProps extends Omit<ComponentProps<'div'>, 'children'> {
  label?: string
}

/** Scout's loading mark: the app's pixel cat (the logo), hopping while it works. Size comes from
 *  `className`; the cat keeps the brand violet whatever text colour surrounds it. */
export function Loader({
  'aria-label': ariaLabel,
  className,
  label = 'Loading',
  role = 'status',
  ...props
}: LoaderProps) {
  return (
    <div {...props} aria-label={ariaLabel ?? label} className={cn('size-8', className)} role={role}>
      <PixelBot color="#7c5cff" mood="work" name="scout-loader" shape="pixel:cat" size="100%" />
    </div>
  )
}
