import { type ReactNode, useState } from 'react'
import { useTranslation } from 'react-i18next'

// Un côté repliable d'un éditeur DSL hors `SplitPane` (Gael, 08/12/2026 : « sur tous les
// DSL il faut la possibilité de collapser la barre d'outils à gauche et la propertygrid
// à droite »). Ouvert : le contenu, avec un bouton pour le replier ; replié : une bande
// étroite qui le rouvre. L'état est retenu par le navigateur (simple confort).

function read(key: string): boolean {
  try {
    return localStorage.getItem(key) === 'yes'
  } catch {
    return false
  }
}

function write(key: string, value: boolean): void {
  try {
    if (value) localStorage.setItem(key, 'yes')
    else localStorage.removeItem(key)
  } catch {
    // Stockage indisponible : l'état vaut pour la visite.
  }
}

export function useCollapsed(id: string): [boolean, (value: boolean) => void] {
  const key = `ossie.collapsed.${id}`
  const [collapsed, setCollapsed] = useState(() => read(key))
  return [
    collapsed,
    (value: boolean) => {
      setCollapsed(value)
      write(key, value)
    },
  ]
}

export function CollapsibleSide({
  side,
  label,
  collapsed,
  onCollapsed,
  children,
}: {
  side: 'left' | 'right'
  label: string
  collapsed: boolean
  onCollapsed: (value: boolean) => void
  children: ReactNode
}) {
  const { t } = useTranslation()
  if (collapsed) {
    return (
      <button
        type="button"
        className={`split-pane-strip split-pane-strip-${side}`}
        aria-label={t('splitExpand', { name: label })}
        title={t('splitExpand', { name: label })}
        aria-expanded={false}
        onClick={() => onCollapsed(false)}
      >
        <span aria-hidden="true">{side === 'left' ? '›' : '‹'}</span>
        <span className="split-pane-strip-label">{label}</span>
      </button>
    )
  }
  return (
    <div className={`collapsible-side collapsible-side-${side}`}>
      <button
        type="button"
        className="collapsible-side-toggle"
        aria-label={t('splitCollapse', { name: label })}
        title={t('splitCollapse', { name: label })}
        aria-expanded={true}
        onClick={() => onCollapsed(true)}
      >
        {side === 'left' ? '‹' : '›'}
      </button>
      {children}
    </div>
  )
}
