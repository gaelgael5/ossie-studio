import { useTranslation } from 'react-i18next'
import type { DomainImpact } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ApiRequestError } from '../errors'

// Liens touchés par la modification d'un dataset, renvoyés par le serveur (409
// `dataset_change_impacts`) avant d'écrire : partagé par le dataset manuel et le
// renommage d'un dataset dérivé (ticket a35376b9), pour une seule confirmation.
//
// Corrections du 05/12/2026 (Gael) : une citation hors du domaine que la personne n'a
// pas le droit de modifier (`forbidden`) ou un objet importé verrouillé (`locked`)
// refuse le renommage (`dataset_rename_forbidden` / `dataset_rename_locked`). Les
// impacts sont alors montrés avec ces citations marquées bloquantes, sans bouton
// « Enregistrer quand même » : le serveur refuserait de nouveau, confirmé ou non.

const KIND_KEYS: Record<DomainImpact['kind'], string> = {
  relationship: 'manualKindRelationship',
  reference: 'manualKindReference',
  metric: 'manualKindMetric',
  definition: 'manualKindDefinition',
  carto_object: 'manualKindCartoObject',
}

const EFFECT_KEYS: Record<DomainImpact['effect'], string> = {
  follows: 'manualEffectFollows',
  removed: 'manualEffectRemoved',
  forbidden: 'manualEffectForbidden',
  locked: 'manualEffectLocked',
}

// Codes d'erreur qui portent des impacts à montrer.
const IMPACT_ERRORS = ['dataset_change_impacts', 'dataset_rename_forbidden', 'dataset_rename_locked']

/** Les impacts portés par une erreur de l'API, ou null si elle n'en porte pas. */
export function impactsOfError(err: unknown): DomainImpact[] | null {
  if (!(err instanceof ApiRequestError) || !IMPACT_ERRORS.includes(err.body.error)) return null
  return (err.body.error_args?.impacts as DomainImpact[] | undefined) ?? []
}

export function isBlocking(impact: DomainImpact): boolean {
  return impact.effect === 'forbidden' || impact.effect === 'locked'
}

function ImpactLine({ impact }: { impact: DomainImpact }) {
  const { t } = useTranslation()
  const kind = t(KIND_KEYS[impact.kind] ?? 'manualKindReference')
  // Citation que la personne ne peut pas lire : un compte, jamais l'identifiant.
  if (impact.count != null) {
    return <>{t('manualImpactCount', { kind, count: impact.count, effect: t(EFFECT_KEYS[impact.effect]) })}</>
  }
  if (impact.effect === 'follows') return <>{t('manualImpactFollows', { kind, name: impact.name })}</>
  if (impact.effect === 'removed') return <>{t('manualImpactRemoved', { kind, name: impact.name })}</>
  return <>{t('manualImpactNamed', { kind, name: impact.name, effect: t(EFFECT_KEYS[impact.effect]) })}</>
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
  const blocked = impacts.some(isBlocking)
  const title = t(blocked ? 'manualImpactsBlockedTitle' : 'manualImpactsTitle')
  return (
    <div className={blocked ? 'banner banner-danger stack stack-tight' : 'banner stack stack-tight'} role="alertdialog" aria-label={title}>
      <strong>{title}</strong>
      <ul className="list-plain small">
        {impacts.map((i) => (
          <li key={`${i.kind}-${i.name}-${i.effect}`} className={isBlocking(i) ? 'text-danger' : undefined}>
            {isBlocking(i) ? (
              <>
                <span className="badge badge-danger">{t('manualImpactBlocking')}</span>{' '}
              </>
            ) : null}
            <ImpactLine impact={i} />
          </li>
        ))}
      </ul>
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('cancelEdit')}
        </button>
        {blocked ? null : (
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={busy}
            busyText={t('domainEditBusy')}
            onClick={onConfirm}
          >
            {t('manualImpactsConfirm')}
          </BusyButton>
        )}
      </div>
    </div>
  )
}
