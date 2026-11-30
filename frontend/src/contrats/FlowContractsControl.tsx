import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { contratPath } from './paths'

// Relation Flux → contrats (ticket 38b57b11). Gael : « c'est un array, pas une seule et
// unique valeur » ; « le contrat + commande optionnelle » ; « c'est l'utilisateur qui
// les met à la main ou un agent ». La propriété de base `contrats` d'une relation Flux,
// dans la fiche : chaque entrée montre son contrat (lien) et son opération ; on ajoute
// en choisissant un contrat, puis une opération parmi les siennes (toutes versions).

export interface FlowContractRef {
  contrat: string
  operation?: string
}

function refsOf(data: unknown): FlowContractRef[] {
  return Array.isArray(data)
    ? data.filter((r): r is FlowContractRef => !!r && typeof (r as FlowContractRef).contrat === 'string')
    : []
}

/** La liste des contrats d'un flux et son ajout (contrat, puis opération facultative).
 * Rendu dans la ligne de la fiche (`PropertySheet`, contrôle `x-flow-contracts`). */
export function FlowContractsEditor({
  value,
  editable,
  onChange,
}: {
  value: unknown
  editable: boolean
  onChange: (next: FlowContractRef[] | undefined) => void
}) {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const session = useSession()
  const canRead = sessionCapabilities(session.data).includes('contrats:read')
  const [adding, setAdding] = useState(false)
  const refs = refsOf(value)
  const set = (next: FlowContractRef[]) => onChange(next.length > 0 ? next : undefined)
  return (
    <div className="flow-contracts">
      {refs.length === 0 && !adding ? <span className="pg-empty">{t('flowContractsNone')}</span> : null}
      {refs.length > 0 ? (
        <ul className="flow-contracts-list">
          {refs.map((ref, index) => (
            <li key={`${ref.contrat}-${ref.operation ?? ''}-${index}`} className="row">
              {canRead ? (
                <Link to={contratPath(ref.contrat)} className="mono">
                  {ref.contrat}
                </Link>
              ) : (
                <span className="mono">{ref.contrat}</span>
              )}
              <span className="muted">{ref.operation ? `· ${ref.operation}` : t('flowContractWhole')}</span>
              {editable ? (
                <button
                  type="button"
                  className="btn btn-sm"
                  aria-label={t('flowContractRemove', { key: ref.contrat })}
                  onClick={() => set(refs.filter((_, i) => i !== index))}
                >
                  {t('contratRemove')}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {editable && canRead && ws.spaceId && ws.branchId ? (
        adding ? (
          <FlowContractPicker
            spaceId={ws.spaceId}
            branchId={ws.branchId}
            onCancel={() => setAdding(false)}
            onPick={(ref) => {
              set([...refs, ref])
              setAdding(false)
            }}
          />
        ) : (
          <button type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            {t('flowContractAdd')}
          </button>
        )
      ) : null}
    </div>
  )
}

function FlowContractPicker({
  spaceId,
  branchId,
  onPick,
  onCancel,
}: {
  spaceId: string
  branchId: string
  onPick: (ref: FlowContractRef) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [contract, setContract] = useState('')
  const [operation, setOperation] = useState('')
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  // Les opérations proposées sont celles du contrat choisi, toutes versions confondues.
  const detail = useQuery({
    queryKey: ['contrat', spaceId, branchId, contract],
    queryFn: () => api.getContrat(spaceId, branchId, contract),
    enabled: !!contract,
  })
  return (
    <div className="row flow-contract-picker">
      <select
        className="input"
        aria-label={t('flowContractChoice')}
        value={contract}
        onChange={(e) => {
          setContract(e.target.value)
          setOperation('')
        }}
      >
        <option value="">{t('flowContractChoose')}</option>
        {(contracts.data?.contracts ?? []).map((c) => (
          <option key={c.key} value={c.key}>
            {c.name} ({c.key})
          </option>
        ))}
      </select>
      <select
        className="input"
        aria-label={t('flowOperationChoice')}
        value={operation}
        disabled={!contract}
        onChange={(e) => setOperation(e.target.value)}
      >
        <option value="">{t('flowContractWholeOption')}</option>
        {(detail.data?.operations ?? []).map((op) => (
          <option key={op} value={op}>
            {op}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="btn btn-sm btn-primary"
        disabled={!contract}
        onClick={() => onPick(operation ? { contrat: contract, operation } : { contrat: contract })}
      >
        {t('flowContractAddConfirm')}
      </button>
      <button type="button" className="btn btn-sm" onClick={onCancel}>
        {t('cancelEdit')}
      </button>
    </div>
  )
}
