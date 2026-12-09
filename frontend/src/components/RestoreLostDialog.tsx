import { useTranslation } from 'react-i18next'
import { ApiRequestError } from '../errors'
import { BusyButton } from './BusyButton'

// Décision de Gael (ticket 35c565de) : « Revenir à une version » fait perdre les fichiers
// créés dans le brouillon ; la perte est confirmée avant, sur le modèle de l'annulation du
// brouillon (`DraftRevert`, `created_lost`). La liste vient du serveur, seul à la lire sous
// le verrou de la vue : l'écran renvoie la demande avec elle, et une liste périmée (fichier
// créé entre-temps) revient par le même refus avec la liste à jour.

/** Fichiers listés ; au-delà, un nombre (comme `DraftRevert`). */
const LISTED = 30

/** Les fichiers créés que le serveur demande de confirmer, ou null pour un autre refus. */
export function restoreLostPaths(err: unknown): string[] | null {
  if (!(err instanceof ApiRequestError) || err.body.error !== 'version_restore_created_lost') return null
  const paths = err.body.error_args?.created_lost
  return Array.isArray(paths) ? paths.filter((p): p is string => typeof p === 'string') : null
}

export function RestoreLostDialog({
  number,
  paths,
  busy,
  onConfirm,
  onCancel,
}: {
  number: number
  paths: readonly string[]
  busy: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const title = t('restoreLostTitle', { number })
  return (
    <div className="modal-backdrop">
      <div className="panel modal-panel stack" role="dialog" aria-modal="true" aria-label={title}>
        <h2 className="section-title">{title}</h2>
        <p className="text-warn" role="alert">
          {t('restoreLostWarning', { count: paths.length })}
        </p>
        <ul className="list-plain stack stack-tight small" aria-label={t('restoreLostList')}>
          {paths.slice(0, LISTED).map((path) => (
            <li key={path}>
              <code>{path}</code>
            </li>
          ))}
          {paths.length > LISTED ? <li className="muted">{t('draftRevertMore', { count: paths.length - LISTED })}</li> : null}
        </ul>
        <div className="row">
          <BusyButton type="button" className="btn btn-danger" busy={busy} busyText={t('restoreLostBusy')} onClick={onConfirm}>
            {t('restoreLostConfirm', { count: paths.length })}
          </BusyButton>
          <button type="button" className="btn" onClick={onCancel}>
            {t('cancel')}
          </button>
        </div>
      </div>
    </div>
  )
}
