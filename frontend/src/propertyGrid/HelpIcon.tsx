import { type CSSProperties, type KeyboardEvent, type MouseEvent, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import type { Schema } from './controls'

// L'aide d'une propriété (epic « Property grid - Aide sur une propriété », ticket
// 77e13556) : le mot-clé standard `description` du JSON Schema. Une propriété qui en a
// une montre une icône ⓘ discrète à côté de son nom — dans toutes les property grids, et
// à côté du titre d'une colonne de liste ; l'aide s'affiche en infobulle au survol et au
// focus clavier. Sans aide : rien.

/** L'aide d'une propriété : sa `description`, si elle dit quelque chose. */
export function helpOf(schema: Schema | undefined): string {
  const text = typeof schema?.description === 'string' ? schema.description.trim() : ''
  return text
}

/** Le signe de l'icône (U+24D8, « i » cerclé). */
const INFO = '\u24d8'
const TIP_WIDTH = 280
const MARGIN = 8

/** L'icône ⓘ et son infobulle. Un bouton atteignable au clavier (`aria-label`
 *  « Aide : <nom> », `aria-describedby` vers l'aide) ; Échap referme l'infobulle.
 *  L'infobulle est posée au-dessus de la page (elle ne se coupe pas au bord d'un
 *  tableau qui défile). */
export function HelpIcon({ name, text }: { name: string; text: string }) {
  const { t } = useTranslation()
  const id = useId()
  const button = useRef<HTMLButtonElement>(null)
  const [hovered, setHovered] = useState(false)
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const [style, setStyle] = useState<CSSProperties>({})
  const open = (hovered || focused) && !dismissed
  useLayoutEffect(() => {
    if (!open || !button.current) return
    const rect = button.current.getBoundingClientRect()
    const left = Math.max(MARGIN, Math.min(rect.left, window.innerWidth - TIP_WIDTH - MARGIN))
    setStyle({ top: rect.bottom + 4, left, maxWidth: TIP_WIDTH })
  }, [open])
  const show = (set: (v: boolean) => void) => () => {
    setDismissed(false)
    set(true)
  }
  // Un clic n'ouvre pas l'édition de la ligne ni le tri d'une colonne : il montre l'aide
  // (utile au toucher).
  const onClick = (e: MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setDismissed(false)
    setFocused(true)
  }
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Escape' && open) {
      e.preventDefault()
      e.stopPropagation()
      setDismissed(true)
    }
  }
  return (
    <>
      <button
        ref={button}
        type="button"
        className="pg-help-icon"
        aria-label={t('pgHelpOf', { name })}
        aria-describedby={id}
        onMouseEnter={show(setHovered)}
        onMouseLeave={() => setHovered(false)}
        onFocus={show(setFocused)}
        onBlur={() => setFocused(false)}
        onClick={onClick}
        onKeyDown={onKeyDown}
      >
        <span aria-hidden="true">{INFO}</span>
      </button>
      {createPortal(
        <span id={id} role="tooltip" className="pg-help-tip" hidden={!open} style={style}>
          {text}
        </span>,
        document.body,
      )}
    </>
  )
}
