import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import { OriginLink } from '../navigation/origin'
import { acceptsDetail } from './detailStandards'

// Ce qu'on peut rattacher à une séquence, dit dans la fenêtre « Rattacher » (Gael,
// 02/12/2026 : « la fenêtre de rattachement n'est pas assez claire »). Avant, une liste
// vide disait seulement « Aucun objet dont le type se détaille en séquence n'existe »,
// sans dire ce qu'est un tel type ni comment l'obtenir.
//
// Une séquence détaille une interaction : un objet d'un type posé sur ArchiMate
// « Interaction applicative » ou « Interaction métier » et réglé « Document de détail :
// Séquence » (`x-details` qui contient `sequence`). Depuis le ticket 2e089666, un type
// d'interaction existant peut aussi l'accepter (bloc « Diagrammes associables »).

const TYPES_PATH = '/cartographie/types'

export function SequenceAttachHelp({ spaceId, branchId, empty }: { spaceId: string; branchId: string; empty: boolean }) {
  const { t } = useTranslation()
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
  })
  const detailing = (types.data?.types ?? []).filter((ty) => acceptsDetail(ty, 'sequence'))
  const typeLinks = detailing.map((ty, i) => (
    <span key={ty.slug}>
      {i > 0 ? ', ' : ''}
      {/* La page du type ramène à la séquence (bug b2a1ef3b). */}
      <OriginLink to={`${TYPES_PATH}/${encodeURIComponent(ty.slug)}`} className="link-strong">
        {ty.title}
      </OriginLink>
    </span>
  ))
  return (
    <div className="stack" aria-label={t('cartoSeqAttachHelpLabel')}>
      <p className="muted small">{t('cartoSeqAttachWhat')}</p>
      {types.isPending ? null : detailing.length === 0 ? (
        <div className="carto-model-warn stack" role="note">
          <strong>{t('cartoSeqAttachNoType')}</strong>
          <ol className="small">
            <li>{t('cartoSeqAttachStep1')}</li>
            <li>{t('cartoSeqAttachStep2')}</li>
            <li>{t('cartoSeqAttachStep3')}</li>
          </ol>
          <span className="small">{t('cartoSeqAttachExisting')}</span>
          <Link to={TYPES_PATH} className="link-strong small">
            {t('cartoSeqAttachGoTypes')}
          </Link>
        </div>
      ) : empty ? (
        <p className="carto-model-warn small" role="note">
          {t('cartoSeqAttachNoObject', { count: detailing.length })} {typeLinks}
        </p>
      ) : (
        <p className="muted small">
          {t('cartoSeqAttachTypes', { count: detailing.length })} {typeLinks}
        </p>
      )}
    </div>
  )
}
