import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from './IconButton'

// La liste des raccourcis d'un écran (ticket fe227f74) : chaque bouton y est avec sa touche.
// Ouverte par un bouton et son raccourci, jamais par « ? » seul (tapé dans un champ, il
// ouvrirait la fenêtre au lieu de s'écrire).

export interface ShortcutRow {
  name: string
  keys: string
}

export function ShortcutsDialog({ rows, onClose }: { rows: ShortcutRow[]; onClose: () => void }) {
  const { t } = useTranslation()
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])
  return (
    <div className="modal-backdrop">
      <div role="dialog" aria-modal="true" aria-label={t('shortcutsTitle')} className="panel modal-panel shortcuts-panel stack">
        <div className="row modal-head">
          <h2>{t('shortcutsTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <table className="table shortcuts-table">
          <tbody>
            {rows.map((row) => (
              <tr key={row.name}>
                <td>{row.name}</td>
                <td>
                  <kbd className="diagram-frame-kbd">{row.keys}</kbd>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted">{t('shortcutsNote')}</p>
      </div>
    </div>
  )
}
