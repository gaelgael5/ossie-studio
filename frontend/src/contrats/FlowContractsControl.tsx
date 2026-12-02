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
 * Rendu dans la ligne de la fiche (`PropertySheet`, contrôle `x-flow-contracts`).
 *
 * Gael (02/12/2026, modèle ArchiMate) : « l'enregistrement ne s'active pas quand je
 * sélectionne le contrat ». Le choix passait par un bouton « Ajouter » distinct, peu
 * visible dans l'inspecteur étroit : sélectionner sans cliquer ne changeait rien et se
 * perdait. Désormais choisir un contrat l'ajoute aussitôt (la fiche ou le modèle devient
 * « modifié »), et l'opération se choisit ensuite sur la ligne de l'entrée. */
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
  const scope = canRead && ws.spaceId && ws.branchId ? { spaceId: ws.spaceId, branchId: ws.branchId } : null
  return (
    <div className="flow-contracts">
      {refs.length === 0 && !adding ? <span className="pg-empty">{t('flowContractsNone')}</span> : null}
      {refs.length > 0 ? (
        <ul className="flow-contracts-list">
          {refs.map((ref, index) => (
            <li key={`${ref.contrat}-${index}`} className="row">
              {canRead ? (
                <Link to={contratPath(ref.contrat)} className="mono">
                  {ref.contrat}
                </Link>
              ) : (
                <span className="mono">{ref.contrat}</span>
              )}
              {editable && scope ? (
                <OperationChoice
                  {...scope}
                  entry={ref}
                  onChange={(operation) =>
                    set(refs.map((r, i) => (i === index ? (operation ? { contrat: r.contrat, operation } : { contrat: r.contrat }) : r)))
                  }
                />
              ) : (
                <span className="muted">{ref.operation ? `· ${ref.operation}` : t('flowContractWhole')}</span>
              )}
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
      {editable && scope ? (
        adding ? (
          <FlowContractPicker
            {...scope}
            onCancel={() => setAdding(false)}
            onPick={(contrat) => {
              set([...refs, { contrat }])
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

/** L'opération d'une entrée : celles de son contrat, toutes versions confondues ; vide =
 *  contrat entier. Une opération enregistrée absente du contrat reste proposée, pour ne
 *  pas l'effacer en silence. */
function OperationChoice({
  spaceId,
  branchId,
  entry,
  onChange,
}: {
  spaceId: string
  branchId: string
  entry: FlowContractRef
  onChange: (operation: string) => void
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['contrat', spaceId, branchId, entry.contrat],
    queryFn: () => api.getContrat(spaceId, branchId, entry.contrat),
  })
  const operations = detail.data?.operations ?? []
  const shown = entry.operation && !operations.includes(entry.operation) ? [entry.operation, ...operations] : operations
  return (
    <select
      className="input"
      aria-label={t('flowOperationOf', { key: entry.contrat })}
      value={entry.operation ?? ''}
      onChange={(e) => onChange(e.target.value)}
    >
      <option value="">{t('flowContractWholeOption')}</option>
      {shown.map((op) => (
        <option key={op} value={op}>
          {op}
        </option>
      ))}
    </select>
  )
}

/** Le choix d'un contrat à ajouter : la sélection l'ajoute aussitôt. */
function FlowContractPicker({
  spaceId,
  branchId,
  onPick,
  onCancel,
}: {
  spaceId: string
  branchId: string
  onPick: (contrat: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  return (
    <div className="row flow-contract-picker">
      <select
        className="input"
        aria-label={t('flowContractChoice')}
        value=""
        autoFocus
        onChange={(e) => {
          if (e.target.value) onPick(e.target.value)
        }}
      >
        <option value="">{t('flowContractChoose')}</option>
        {(contracts.data?.contracts ?? []).map((c) => (
          <option key={c.key} value={c.key}>
            {c.name} ({c.key})
          </option>
        ))}
      </select>
      <button type="button" className="btn btn-sm" onClick={onCancel}>
        {t('cancelEdit')}
      </button>
    </div>
  )
}
