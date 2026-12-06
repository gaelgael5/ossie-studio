import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { RenameDatasetDialog } from '../pages/RenameDatasetDialog'

export interface AssetDomain {
  name: string
  label: string
  /** Nom du dataset dérivé de l'asset dans ce domaine (chaque domaine a le sien). */
  dataset?: string
}

// Les domaines où l'asset est utilisé, dans la fiche de la Curation. Le ticket a35376b9
// (critère 1) : puisque la Curation les montre, le renommage du dataset dérivé y est
// proposé pour chacun, par le même dialogue que l'écran du domaine.
export function AssetDomains({
  spaceId,
  branchId,
  domains,
  canWrite,
}: {
  spaceId: string
  branchId: string
  domains: AssetDomain[]
  canWrite: boolean
}) {
  const { t } = useTranslation()
  const [renaming, setRenaming] = useState<{ domain: string; dataset: string } | null>(null)
  if (domains.length === 0) return null
  return (
    <>
      <p className="small">
        {t('domainMemberOf')}{' '}
        {domains.map((d, i) => (
          <span key={d.name}>
            {i > 0 ? ', ' : ''}
            <Link to={`/domaines/${encodeURIComponent(d.name)}`}>{d.label}</Link>
            {d.dataset ? <span className="muted"> ({d.dataset})</span> : null}
            {canWrite && d.dataset ? (
              <>
                {' '}
                <button
                  type="button"
                  className="btn-link small"
                  aria-label={t('renameDatasetIn', { name: d.dataset, domain: d.label })}
                  onClick={() => setRenaming({ domain: d.name, dataset: d.dataset ?? '' })}
                >
                  {t('renameDataset')}
                </button>
              </>
            ) : null}
          </span>
        ))}
      </p>
      {renaming ? (
        <RenameDatasetDialog
          spaceId={spaceId}
          branchId={branchId}
          domain={renaming.domain}
          dataset={renaming.dataset}
          onClose={() => setRenaming(null)}
        />
      ) : null}
    </>
  )
}
