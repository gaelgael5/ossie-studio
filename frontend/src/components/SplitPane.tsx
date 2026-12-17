import { type KeyboardEvent, type MutableRefObject, type PointerEvent, type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSession } from '../hooks'

// Barre de séparation redimensionnable entre une liste et son panneau de détail
// (ticket f74c8e74, epic « Property grid ». Gael, 28/11 : « prévois une splitbarre
// pour resizer les deux côtés »). Un seul composant pour les écrans liste / détail.
//
// Choix : composant maison plutôt qu'une dépendance. Le besoin tient en une grille
// à trois colonnes et quelques gestes (glisser, flèches, double-clic). La largeur
// est celle de la partie gauche, en pixels, retenue par écran et par utilisateur
// dans le stockage du navigateur (simple confort : sans stockage, la largeur par
// défaut s'applique).

/** Aucun des deux côtés ne descend sous cette largeur (critère 3). */
export const SPLIT_MIN = 260
/** Pas des flèches du clavier (critère 2). */
export const SPLIT_STEP = 24
const GUTTER = 12

function storageKey(id: string, userId: string | undefined): string {
  return `ossie.split.${id}.${userId ?? 'anonyme'}`
}

function readWidth(key: string): number | null {
  try {
    const value = Number(localStorage.getItem(key))
    return Number.isFinite(value) && value > 0 ? value : null
  } catch {
    return null
  }
}

function writeWidth(key: string, value: number | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, String(Math.round(value)))
  } catch {
    // Stockage indisponible (navigation privée…) : la largeur vaut pour la visite.
  }
}

/** Largeur ramenée dans les bornes du conteneur. */
export function clampWidth(width: number, container: number): number {
  const max = container - GUTTER - SPLIT_MIN
  if (max < SPLIT_MIN) return SPLIT_MIN
  return Math.min(Math.max(width, SPLIT_MIN), max)
}

type Props = {
  /** Identifiant de l'écran : la largeur retenue lui est propre (critère 4). */
  id: string
  /** Part de la largeur donnée à gauche par défaut (0,5 = moitié). */
  defaultRatio?: number
  left: ReactNode
  right: ReactNode
  className?: string
  /** Le côté qui se replie (Gael, 08/12/2026 : « sur tous les DSL il faut la possibilité
   * de collapser la barre d'outils à gauche et la propertygrid à droite »), et son nom
   * (lu sur le bouton). Replié, il laisse une bande étroite qui le rouvre. */
  collapsible?: 'left' | 'right'
  collapseLabel?: string
  /** Reçoit de quoi replier ou rouvrir le côté depuis l'écran (raccourci F4 du modèle). */
  toggleRef?: MutableRefObject<(() => void) | null>
}

/** Largeur de la bande d'un côté replié. */
const STRIP = 28

function readCollapsed(key: string): boolean {
  try {
    return localStorage.getItem(`${key}.collapsed`) === 'yes'
  } catch {
    return false
  }
}

function writeCollapsed(key: string, value: boolean): void {
  try {
    if (value) localStorage.setItem(`${key}.collapsed`, 'yes')
    else localStorage.removeItem(`${key}.collapsed`)
  } catch {
    // Stockage indisponible : l'état vaut pour la visite.
  }
}

export function SplitPane({ id, defaultRatio = 0.5, left, right, className, collapsible, collapseLabel = '', toggleRef }: Props) {
  const { t } = useTranslation()
  const session = useSession()
  const key = storageKey(id, session.data?.user?.email)
  const host = useRef<HTMLDivElement>(null)
  const [container, setContainer] = useState(0)
  const [stored, setStored] = useState<number | null>(() => readWidth(key))
  const [dragging, setDragging] = useState(false)
  const [collapsed, setCollapsedState] = useState(() => (collapsible ? readCollapsed(key) : false))
  const setCollapsed = (value: boolean) => {
    setCollapsedState(value)
    writeCollapsed(key, value)
  }
  useEffect(() => {
    if (!toggleRef) return
    toggleRef.current = collapsible ? () => setCollapsed(!collapsed) : null
  })

  // L'utilisateur peut arriver après le premier rendu (session chargée) : relire.
  useEffect(() => {
    setStored(readWidth(key))
    if (collapsible) setCollapsedState(readCollapsed(key))
  }, [key, collapsible])

  // Suivre la largeur du conteneur : une valeur retenue devenue trop grande pour la
  // fenêtre est ramenée dans les bornes, sans être réécrite.
  useLayoutEffect(() => {
    const node = host.current
    if (!node) return
    const measure = () => setContainer(node.getBoundingClientRect().width)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])

  // Trop étroit pour deux côtés de 260 px : le panneau passe sous la liste, la
  // barre disparaît (critère 6).
  const stacked = container > 0 && container < SPLIT_MIN * 2 + GUTTER
  const fallback = container > 0 ? container * defaultRatio : SPLIT_MIN
  const width = clampWidth(stored ?? fallback, container || SPLIT_MIN * 2 + GUTTER)

  const commit = useCallback(
    (next: number | null) => {
      setStored(next)
      writeWidth(key, next)
    },
    [key],
  )

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    // Bouton principal seulement (un clic droit ne déplace pas la barre).
    if (e.button > 0) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    setDragging(true)
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging || !host.current) return
    const box = host.current.getBoundingClientRect()
    setStored(clampWidth(e.clientX - box.left - GUTTER / 2, box.width))
  }
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragging) return
    e.currentTarget.releasePointerCapture(e.pointerId)
    setDragging(false)
    writeWidth(key, width)
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    commit(clampWidth(width + (e.key === 'ArrowRight' ? SPLIT_STEP : -SPLIT_STEP), container))
  }

  // Pendant le glissement, aucune sélection de texte parasite (critère 1).
  useEffect(() => {
    if (!dragging) return
    document.body.classList.add('split-dragging')
    return () => document.body.classList.remove('split-dragging')
  }, [dragging])

  const percent = container > 0 ? Math.round((width / container) * 100) : 50
  if (collapsible && collapsed && !stacked) {
    // Replié : une bande étroite à la place du côté, qui le rouvre.
    const strip = (
      <button
        key="strip"
        type="button"
        className={`split-pane-strip split-pane-strip-${collapsible}`}
        aria-label={t('splitExpand', { name: collapseLabel })}
        title={t('splitExpand', { name: collapseLabel })}
        aria-expanded={false}
        onClick={() => setCollapsed(false)}
      >
        <span aria-hidden="true">{collapsible === 'left' ? '›' : '‹'}</span>
        <span className="split-pane-strip-label">{collapseLabel}</span>
      </button>
    )
    return (
      <div
        ref={host}
        className={`split-pane split-pane-collapsed${className ? ` ${className}` : ''}`}
        style={{
          gridTemplateColumns: collapsible === 'left' ? `${STRIP}px minmax(0, 1fr)` : `minmax(0, 1fr) ${STRIP}px`,
        }}
        data-testid={`split-${id}`}
      >
        {/* Ticket 38acf87b : les côtés portent la même clé dans les deux rendus. React
            rapproche les enfants par position : sans clé, le côté droit (3e enfant déplié,
            2e replié) était démonté, et avec lui l'éditeur et son dessin non enregistré. */}
        {collapsible === 'left' ? strip : <div key="left" className="split-pane-side">{left}</div>}
        {collapsible === 'left' ? <div key="right" className="split-pane-side">{right}</div> : strip}
      </div>
    )
  }
  const collapseButton =
    collapsible && !stacked ? (
      <button
        type="button"
        className={`split-pane-collapse split-pane-collapse-${collapsible}`}
        aria-label={t('splitCollapse', { name: collapseLabel })}
        title={t('splitCollapse', { name: collapseLabel })}
        aria-expanded={true}
        // Le bouton est sur la barre : il ne déclenche pas le glissement.
        onPointerDown={(e) => e.stopPropagation()}
        onClick={() => setCollapsed(true)}
      >
        {collapsible === 'left' ? '‹' : '›'}
      </button>
    ) : null
  return (
    <div
      ref={host}
      className={`split-pane${stacked ? ' split-pane-stacked' : ''}${className ? ` ${className}` : ''}`}
      style={stacked ? undefined : { gridTemplateColumns: `${Math.round(width)}px ${GUTTER}px minmax(${SPLIT_MIN}px, 1fr)` }}
      data-testid={`split-${id}`}
    >
      {/* Mêmes clés que le rendu replié (ticket 38acf87b). */}
      <div key="left" className="split-pane-side">{left}</div>
      {stacked ? null : (
        <div
          key="bar"
          role="separator"
          aria-orientation="vertical"
          aria-label={t('splitLabel')}
          aria-valuenow={percent}
          aria-valuemin={0}
          aria-valuemax={100}
          tabIndex={0}
          title={t('splitHint')}
          className={`split-pane-bar${dragging ? ' split-pane-bar-active' : ''}`}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onKeyDown={onKeyDown}
          onDoubleClick={() => commit(null)}
        >
          <span className="split-pane-grip" aria-hidden="true" />
          {collapseButton}
        </div>
      )}
      <div key="right" className="split-pane-side">{right}</div>
    </div>
  )
}
