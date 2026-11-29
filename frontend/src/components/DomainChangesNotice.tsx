import { Link } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { DomainChange } from '../apiClient'

// Le dataset dérivé suit son asset (ticket f4cf2f77) : une écriture d'asset dans la
// Curation (revue appliquée, champ retiré, rafraîchissement) fait suivre les datasets
// dérivés des domaines dans le même enregistrement. Cet avis dit ce qui a changé.

const KEYS: Record<DomainChange['kind'], string> = {
  datatype: 'domainChangeDatatype',
  field_removed: 'domainChangeFieldRemoved',
  relationship_removed: 'domainChangeRelationshipRemoved',
  reference_removed: 'domainChangeReferenceRemoved',
  primary_key_removed: 'domainChangePrimaryKeyRemoved',
  unique_key_removed: 'domainChangeUniqueKeyRemoved',
}

function describe(t: TFunction, change: DomainChange): string {
  return t(KEYS[change.kind], {
    name: change.name,
    before: change.before || '—',
    after: change.after || '—',
  })
}

export function DomainChangesNotice({ changes }: { changes: DomainChange[] }) {
  const { t } = useTranslation()
  if (changes.length === 0) return null
  const groups = new Map<string, DomainChange[]>()
  for (const change of changes) {
    const key = `${change.domain}\u0000${change.dataset}`
    groups.set(key, [...(groups.get(key) ?? []), change])
  }
  return (
    <div className="banner stack stack-tight" role="status">
      <strong>{t('domainChangesTitle', { count: changes.length })}</strong>
      <ul className="list-plain stack stack-tight">
        {[...groups.values()].map((items) => (
          <li key={`${items[0].domain}/${items[0].dataset}`}>
            <Link to={`/domaines/${encodeURIComponent(items[0].domain)}`}>{items[0].domain}</Link>
            {` · ${items[0].dataset} : `}
            {items.map((c) => describe(t, c)).join(' ; ')}
          </li>
        ))}
      </ul>
    </div>
  )
}
