import { useTranslation } from 'react-i18next'
import { IconButton } from '../components/IconButton'

// Pièces communes aux fenêtres des onglets Processus (ticket 7e061c3e) et Décisions
// (ticket c5a78542) : la fenêtre simple et une ligne de vérification d'un fichier importé.

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const { t } = useTranslation()
  return (
    <div role="dialog" aria-label={title} className="dialog-backdrop">
      <div className="panel dialog-panel stack">
        <div className="row dialog-head">
          <h2>{title}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        {children}
      </div>
    </div>
  )
}

export function Check({ state, children }: { state: 'ok' | 'warn' | 'ko'; children: React.ReactNode }) {
  const mark = { ok: '✓', warn: '!', ko: '✗' }[state]
  return (
    <li className={`carto-check carto-check-${state}`}>
      <span className="carto-check-mark" aria-hidden="true">
        {mark}
      </span>
      {children}
    </li>
  )
}
