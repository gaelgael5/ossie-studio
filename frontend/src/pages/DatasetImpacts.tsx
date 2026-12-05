import { useTranslation } from 'react-i18next'
import type { DomainImpact } from '../apiClient'
import { BusyButton } from '../components/BusyButton'

// Liens touchés par la modification d'un dataset, renvoyés par le serveur (409
// `dataset_change_impacts`) avant d'écrire : partagé par le dataset manuel et le
// renommage d'un dataset dérivé (ticket a35376b9), pour une seule confirmation.

const KIND_KEYS: Record<DomainImpact['kind'], string> = {
  relationship: 'manualKindRelationship',
  reference: 'manualKindReference',
  metric: 'manualKindMetric',
  definition: 'manualKindDefinition',
  carto_object: 'manualKindCartoObject',
}

export function DatasetImpacts({
  impacts,
  busy,
  onCancel,
  onConfirm,
}: {
  impacts: DomainImpact[]
  busy: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="banner stack stack-tight" role="alertdialog" aria-label={t('manualImpactsTitle')}>
      <strong>{t('manualImpactsTitle')}</strong>
      <ul className="list-plain small">
        {impacts.map((i) => (
          <li key={`${i.kind}-${i.name}`}>
            {t(i.effect === 'follows' ? 'manualImpactFollows' : 'manualImpactRemoved', {
              kind: t(KIND_KEYS[i.kind] ?? 'manualKindReference'),
              name: i.name,
            })}
          </li>
        ))}
      </ul>
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('cancelEdit')}
        </button>
        <BusyButton
          type="button"
          className="btn btn-sm btn-primary"
          busy={busy}
          busyText={t('domainEditBusy')}
          onClick={onConfirm}
        >
          {t('manualImpactsConfirm')}
        </BusyButton>
      </div>
    </div>
  )
}
