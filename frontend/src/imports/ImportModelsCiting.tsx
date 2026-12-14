import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import type { ImportModelCiting } from '../apiClient'

// Les modèles de la cartographie qui citent un objet que l'import va supprimer
// (ticket c2639308). Gael (02/12/2026) : un import a supprimé VNT-0007, recréé sous
// VNT-0007-1, et le modèle « [le modèle concerné] » est resté cassé sans que personne ne soit prévenu.
// C'est un avertissement, affiché avant le bouton d'import : la présence dans un
// modèle ne retient pas l'objet (décision du ticket 6d36073b), et l'import ne réécrit
// jamais un modèle. La personne corrige le fichier ou la stratégie, ou répare les
// modèles ensuite (ticket c152f66b).

const MODEL_PATH = '/cartographie/modeles'

/** `after` : le compte rendu d'un import fait (les objets sont déjà supprimés). */
export function ImportModelsCiting({ models, after = false }: { models: ImportModelCiting[]; after?: boolean }) {
  const { t } = useTranslation()
  if (models.length === 0) return null
  return (
    <div className="carto-model-warn stack" role="note" aria-label={t('importModelsCitingLabel')}>
      <strong>{t(after ? 'importModelsCitingDoneTitle' : 'importModelsCitingTitle', { count: models.length })}</strong>
      <ul className="small">
        {models.map((m) => (
          <li key={m.slug}>
            <Link to={`${MODEL_PATH}/${encodeURIComponent(m.slug)}`} className="link-strong">
              {m.name || m.slug}
            </Link>{' '}
            <span className="mono muted">{m.slug}</span>
            {' — '}
            {t('importModelsCitingObjects', { count: m.objects.length })}{' '}
            <span className="mono">{m.objects.join(', ')}</span>
          </li>
        ))}
      </ul>
      <span className="small">{t(after ? 'importModelsCitingDoneHint' : 'importModelsCitingHint')}</span>
    </div>
  )
}
