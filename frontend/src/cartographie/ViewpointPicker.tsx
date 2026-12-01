import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

// Le choix du point de vue d'une vue (fenêtre « Nouveau modèle », ticket 773a9504, Gael :
// « dans le menu qui donne les points de vue il faut la possibilité de voir en survol de
// la souris la raison de ce type de vue »). Une liste native ne montre pas d'infobulle
// sur ses options sous macOS (le menu est celui du système) : d'où cette liste maison.
// Le survol ou le parcours au clavier affiche la raison à côté de la liste, sans choisir ;
// un clic ou Entrée choisit. La raison du point de vue choisi reste écrite dessous.

export interface ViewpointOption {
  id: string
  label: string
  purpose?: string
}

export function ViewpointPicker({
  value,
  options,
  onChange,
}: {
  value: string
  options: ViewpointOption[]
  onChange: (id: string) => void
}) {
  const { t } = useTranslation()
  const listId = useId()
  const [open, setOpen] = useState(false)
  // L'option mise en avant (survol ou flèches) ; la première est « aucun ».
  const all: ViewpointOption[] = [{ id: '', label: t('cartoModelViewpointNone'), purpose: t('cartoModelViewpointNonePurpose') }, ...options]
  const [active, setActive] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const chosen = all.find((o) => o.id === value) ?? all[0]
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const openList = () => {
    setActive(Math.max(0, all.findIndex((o) => o.id === value)))
    setOpen(true)
  }
  const choose = (o: ViewpointOption) => {
    onChange(o.id)
    setOpen(false)
  }
  const onKey = (e: React.KeyboardEvent) => {
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault()
        openList()
      }
      return
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((i) => Math.min(all.length - 1, i + 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => Math.max(0, i - 1))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      choose(all[active])
    } else if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      setOpen(false)
    }
  }
  const shown = all[active]
  return (
    <div className="viewpoint-picker" ref={box}>
      <button
        type="button"
        className="select viewpoint-picker-button"
        aria-label={t('cartoModelViewpoint')}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={onKey}
      >
        {chosen.label}
      </button>
      {open ? (
        <div className="viewpoint-picker-pop">
          <ul id={listId} role="listbox" className="viewpoint-picker-list" aria-label={t('cartoModelViewpoint')}>
            {all.map((o, i) => (
              <li
                key={o.id || 'none'}
                role="option"
                aria-selected={o.id === value}
                className={`viewpoint-picker-option${i === active ? ' active' : ''}${o.id === value ? ' chosen' : ''}`}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(o)}
              >
                {o.label}
              </li>
            ))}
          </ul>
          <div className="viewpoint-picker-purpose" role="note" aria-label={t('cartoModelViewpointPurpose')}>
            <strong>{shown.label}</strong>
            <p>{shown.purpose || t('cartoModelViewpointNoPurpose')}</p>
          </div>
        </div>
      ) : null}
      {chosen.id && chosen.purpose ? <span className="field-hint viewpoint-picker-chosen">{chosen.purpose}</span> : null}
    </div>
  )
}
