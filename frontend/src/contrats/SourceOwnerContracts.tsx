import { useTranslation } from 'react-i18next'
import type { SourceOwnedContract } from '../apiClient'
import { ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'

// Propriétaire d'une source changé (ticket a7e882d1, epic 672f74a7). Gael, 17/12/2026 :
// « proposer la mise à jour » des contrats déjà exposés depuis la source. La fenêtre de la
// source montre cette liste avant d'écrire : la personne coche les contrats qui suivent ; ceux
// qui ont un autre propriétaire (posé à la main) arrivent décochés, pour ne pas l'écraser sans
// le demander. Le serveur dit la case proposée (`checked`), même règle que l'agent.

export function SourceOwnerContracts({
  spaceId,
  branchId,
  owner,
  contracts,
  checked,
  onToggle,
  onBack,
}: {
  spaceId: string
  branchId: string
  /** Le nouveau propriétaire de la source (`type/CLÉ`) ; vide : retiré. */
  owner: string
  contracts: SourceOwnedContract[]
  checked: ReadonlySet<string>
  onToggle: (key: string, next: boolean) => void
  onBack: () => void
}) {
  const { t } = useTranslation()
  const { index } = useCartoObjectIndex(spaceId, branchId)
  return (
    <section className="stack" aria-label={t('sourceOwnerContractsTitle')}>
      <h3 className="panel-label">{t('sourceOwnerContractsTitle')}</h3>
      <p>
        {owner
          ? t('sourceOwnerContractsIntro', { owner: ownerLabel(owner, index.get(owner)) })
          : t('sourceOwnerContractsIntroRemoved')}
      </p>
      <table className="table">
        <thead>
          <tr>
            <th>{t('sourceOwnerContractsUpdate')}</th>
            <th>{t('sourceOwnerContractsKey')}</th>
            <th>{t('sourceOwnerContractsName')}</th>
            <th>{t('sourceOwnerContractsCurrent')}</th>
          </tr>
        </thead>
        <tbody>
          {contracts.map((c) => (
            <tr key={c.key}>
              <td>
                <input
                  type="checkbox"
                  aria-label={t('sourceOwnerContractsUpdateOne', { key: c.key })}
                  checked={checked.has(c.key)}
                  onChange={(e) => onToggle(c.key, e.target.checked)}
                />
              </td>
              <td className="mono">{c.key}</td>
              <td>{c.name}</td>
              <td>{c.owner ? ownerLabel(c.owner, index.get(c.owner)) : <span className="muted">{t('ownerFieldNone')}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={onBack}>
          {t('sourceOwnerContractsBack')}
        </button>
      </div>
    </section>
  )
}
