import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDuplicateGroup } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { errorMessages } from '../errors'
import { ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'

// « Rechercher les doublons » (Gael, 18/12/2026 : « Quand on appuie sur le bouton tu cherches
// les doublons présumés. puis à la place des contrats tu affiches les candidats […] tu les
// ranges par association par lignes. tu laisses l'utilisateur recocher les items. puis
// appuyer sur le bouton »). Le serveur propose les lignes (`contrats/duplicates.py`) ; chaque
// ligne part cochée, la personne décoche ce qui n'est pas un doublon, et le bouton de la
// ligne ouvre la comparaison puis l'association, comme les contrats cochés de la liste.

/** Au plus autant de contrats comparés d'un coup (`MAX_COMPARED` côté serveur). */
export const MAX_COMPARED = 10

export const DUPLICATES_QUERY = 'contrats-doublons'

export function DuplicatesPanel({
  spaceId,
  branchId,
  domain,
  onClose,
  onCompare,
}: {
  spaceId: string
  branchId: string
  /** Le domaine ouvert : la recherche s'y limite ; absent (racine) : tous les domaines. */
  domain?: string
  onClose: () => void
  onCompare: (keys: string[]) => void
}) {
  const { t } = useTranslation()
  const found = useQuery({
    queryKey: [DUPLICATES_QUERY, spaceId, branchId, domain ?? ''],
    queryFn: () => api.contratDuplicates(spaceId, branchId, domain),
  })
  const groups = found.data?.groups ?? []
  // Le propriétaire de chaque contrat, nommé (Gael, 19/12/2026 : « il faut être capable de
  // voir les owner dans la liste ») ; une ligne peut en mêler deux, et le dit.
  const owners = useCartoObjectIndex(spaceId, branchId).index
  const ownerName = (ref: string | undefined) => (ref ? ownerLabel(ref, owners.get(ref)) : '')
  return (
    <section className="panel stack contrats-duplicates" aria-label={t('contratDuplicatesTitle')}>
      <div className="row">
        <h2 className="contrats-duplicates-title">{t('contratDuplicatesTitle')}</h2>
        {found.isSuccess ? <span className="muted small">{t('contratDuplicatesCount', { count: groups.length })}</span> : null}
        <button type="button" className="btn btn-sm push-right" onClick={onClose}>
          {t('contratDuplicatesClose')}
        </button>
      </div>
      <p className="muted small">{t('contratDuplicatesIntro')}</p>
      <ErrorList messages={found.error ? errorMessages(t, found.error) : []} />
      {found.isPending ? (
        <p className="muted" role="status">
          {t('contratDuplicatesSearching')}
        </p>
      ) : null}
      {found.isSuccess && groups.length === 0 ? <p className="empty-note">{t('contratDuplicatesNone')}</p> : null}
      {groups.map((group) => (
        <DuplicateRow key={group.contracts.map((c) => c.key).join('|')} group={group} ownerName={ownerName} onCompare={onCompare} />
      ))}
    </section>
  )
}

function DuplicateRow({
  group,
  ownerName,
  onCompare,
}: {
  group: ContratDuplicateGroup
  ownerName: (ref: string | undefined) => string
  onCompare: (keys: string[]) => void
}) {
  const { t } = useTranslation()
  const [checked, setChecked] = useState(() => new Set(group.contracts.map((c) => c.key)))
  const keys = group.contracts.map((c) => c.key).filter((k) => checked.has(k))
  const toggle = (key: string) => {
    const next = new Set(checked)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    setChecked(next)
  }
  const names = new Map(group.contracts.map((c) => [c.key, c.name]))
  const tooMany = keys.length > MAX_COMPARED
  return (
    <div className="contrats-duplicate-row" role="group" aria-label={t('contratDuplicatesRow', { names: group.contracts.map((c) => c.name).join(', ') })}>
      <ul className="contrats-duplicate-items">
        {group.contracts.map((c) => (
          <li key={c.key}>
            <label className="contrats-duplicate-item">
              <input type="checkbox" checked={checked.has(c.key)} onChange={() => toggle(c.key)} />
              <span className="contrats-duplicate-name">{c.name}</span>
              <span className="mono muted small">{c.key}</span>
              <span className="muted small">
                {[c.domain_label || c.domain, c.latest_version ?? t('contratDuplicatesNoVersion')].filter(Boolean).join(' · ')}
              </span>
              <span className={`contrats-duplicate-owner small${group.owners_differ ? ' differ' : ''}`}>
                {c.owner ? t('contratOwnerChip', { owner: ownerName(c.owner) }) : t('contratDuplicatesNoOwner')}
              </span>
            </label>
          </li>
        ))}
      </ul>
      {group.owners_differ ? <p className="carto-model-warn small">{t('contratDuplicatesOwnersDiffer')}</p> : null}
      <ul className="contrats-duplicate-reasons small">
        {group.pairs.map((p) => (
          <li key={`${p.a}|${p.b}`}>
            {t('contratDuplicatesPair', {
              a: names.get(p.a) ?? p.a,
              b: names.get(p.b) ?? p.b,
              reasons: p.reasons
                .map((r) => t(`contratDuplicatesReason.${r}`, { share: Math.round((p.methods_share ?? 0) * 100) }))
                .join(', '),
            })}
          </li>
        ))}
      </ul>
      <div className="row">
        <button
          type="button"
          className="btn btn-primary btn-sm"
          disabled={keys.length < 2 || tooMany}
          title={keys.length < 2 ? t('contratCompareButtonHint') : tooMany ? t('contratDuplicatesTooMany', { max: MAX_COMPARED }) : undefined}
          onClick={() => onCompare(keys)}
        >
          {t('contratCompareButton', { count: keys.length })}
        </button>
      </div>
    </div>
  )
}
