import { useEffect, useState } from 'react'
import type { RefObject } from 'react'

/** La largeur d'un élément, suivie quand elle change (treemap, Sankey) ; `fallback` avant
 * la première mesure et sans ResizeObserver (tests). */
export function useElementWidth(ref: RefObject<HTMLElement | null>, fallback: number): number {
  const [width, setWidth] = useState(fallback)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(() => {
      if (el.clientWidth > 0) setWidth(el.clientWidth)
    })
    observer.observe(el)
    if (el.clientWidth > 0) setWidth(el.clientWidth)
    return () => observer.disconnect()
  }, [ref])
  return width
}
