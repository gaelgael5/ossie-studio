import { type KeyboardEvent, type PointerEvent, type ReactNode, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { SPLIT_STEP } from '../components/SplitPane'
import { COMPANION_DEFAULT_WIDTH, COMPANION_MIN_WIDTH, useCompanion } from './CompanionProvider'
import { CompanionPanel } from './CompanionPanel'

// Zone de travail : l'application à gauche, le volet du compagnon à droite (Gael :
// « à gauche la fenêtre pour naviguer, et sur la partie droite dans un second volet
// la conversation avec l'agent »). La barre se manie comme celle entre liste et fiche
// (SplitPane : glisser, flèches, double-clic pour la largeur par défaut) ; elle n'est
// pas réutilisée telle quelle parce que SplitPane retient la largeur de GAUCHE et
// remonterait la page à l'ouverture du volet : ici la page garde sa place dans
// l'arbre React, seul le volet apparaît ou disparaît à côté.

/** La page garde au moins cette largeur quand on élargit le volet. */
const PAGE_MIN = 480

export function CompanionDock({ children }: { children: ReactNode }) {
  const companion = useCompanion()
  const open = companion?.open ?? false
  return (
    <div className={`app-workarea${open ? ' app-workarea-docked' : ''}`}>
      {children}
      {companion?.companion ? (
        <>
          {open ? <DockBar /> : null}
          {/* Monté même fermé : une réponse en cours continue de s'écrire. */}
          <aside
            className="companion-dock"
            hidden={!open}
            style={{ width: companion.width }}
            aria-label={companion.companion.label}
          >
            <CompanionPanel />
          </aside>
        </>
      ) : null}
    </div>
  )
}

function DockBar() {
  const { t } = useTranslation()
  const companion = useCompanion()
  const [dragging, setDragging] = useState(false)
  const bar = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!dragging) return
    document.body.classList.add('split-dragging')
    return () => document.body.classList.remove('split-dragging')
  }, [dragging])
  if (!companion) return null
  const clamp = (width: number) => {
    const area = bar.current?.parentElement?.getBoundingClientRect().width ?? window.innerWidth
    return Math.min(Math.max(width, COMPANION_MIN_WIDTH), Math.max(COMPANION_MIN_WIDTH, area - PAGE_MIN))
  }
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button > 0) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    setDragging(true)
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return
    const right = bar.current?.parentElement?.getBoundingClientRect().right ?? window.innerWidth
    companion.setWidth(clamp(right - e.clientX))
  }
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return
    e.currentTarget.releasePointerCapture(e.pointerId)
    setDragging(false)
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    // Flèche gauche : la barre part à gauche, le volet s'élargit.
    companion.setWidth(clamp(companion.width + (e.key === 'ArrowLeft' ? SPLIT_STEP : -SPLIT_STEP)))
  }
  return (
    <div
      ref={bar}
      role="separator"
      aria-orientation="vertical"
      aria-label={t('companionSplitLabel')}
      aria-valuenow={Math.round(companion.width)}
      aria-valuemin={COMPANION_MIN_WIDTH}
      tabIndex={0}
      title={t('splitHint')}
      className={`split-pane-bar companion-dock-bar${dragging ? ' split-pane-bar-active' : ''}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onKeyDown={onKeyDown}
      onDoubleClick={() => companion.setWidth(COMPANION_DEFAULT_WIDTH)}
    >
      <span className="split-pane-grip" aria-hidden="true" />
    </div>
  )
}
