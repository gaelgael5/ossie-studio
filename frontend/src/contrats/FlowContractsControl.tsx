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
  /** Schéma complémentaire de cette opération (ticket 3d6e0c06), facultatif. */
  schema?: string
  /** Version du schéma ; absente = la dernière. */
  version?: string
}

/** L'entrée sans ses champs vides (le YAML n'écrit que ce qui est choisi). Un schéma
 * n'existe que sous une opération, une version que sous un schéma : le serveur refuse
 * sinon, l'écran ne le propose donc pas. */
function cleaned(ref: FlowContractRef): FlowContractRef {
  const out: FlowContractRef = { contrat: ref.contrat }
  if (ref.operation) out.operation = ref.operation
  if (ref.operation && ref.schema) out.schema = ref.schema
  if (ref.operation && ref.schema && ref.version) out.version = ref.version
  return out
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
                <>
                  <OperationChoice
                    {...scope}
                    entry={ref}
                    // Changer d'opération retire le schéma : il est rattaché à l'ancienne.
                    onChange={(operation) => set(refs.map((r, i) => (i === index ? cleaned({ contrat: r.contrat, operation }) : r)))}
                  />
                  {ref.operation ? (
                    <SchemaChoice {...scope} entry={ref} onChange={(next) => set(refs.map((r, i) => (i === index ? cleaned(next) : r)))} />
                  ) : null}
                </>
              ) : (
                <span className="muted">
                  {ref.operation ? `· ${ref.operation}` : t('flowContractWhole')}
                  {ref.schema ? (
                    <>
                      {' · '}
                      {canRead ? <Link to={contratPath(ref.contrat)}>{t('flowSchemaShown', { schema: ref.schema })}</Link> : t('flowSchemaShown', { schema: ref.schema })}
                      {ref.version ? ` (${ref.version})` : ''}
                    </>
                  ) : null}
                </span>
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

/** Le schéma complémentaire (ticket 3d6e0c06) : parmi ceux **de cette opération**, puis
 *  une version facultative (vide = la dernière). Un choix enregistré absent du contrat
 *  reste proposé, pour ne pas l'effacer en silence (il est signalé par le serveur). */
function SchemaChoice({
  spaceId,
  branchId,
  entry,
  onChange,
}: {
  spaceId: string
  branchId: string
  entry: FlowContractRef
  onChange: (next: FlowContractRef) => void
}) {
  const { t } = useTranslation()
  const detail = useQuery({
    queryKey: ['contrat', spaceId, branchId, entry.contrat],
    queryFn: () => api.getContrat(spaceId, branchId, entry.contrat),
  })
  const schemas = (detail.data?.schemas ?? []).filter((s) => s.operation === entry.operation)
  const keys = schemas.map((s) => s.key)
  const shownKeys = entry.schema && !keys.includes(entry.schema) ? [entry.schema, ...keys] : keys
  if (shownKeys.length === 0) return null
  const versions = schemas.find((s) => s.key === entry.schema)?.versions.map((v) => v.name) ?? []
  const shownVersions = entry.version && !versions.includes(entry.version) ? [entry.version, ...versions] : versions
  return (
    <>
      <select
        className="input"
        aria-label={t('flowSchemaOf', { operation: entry.operation })}
        value={entry.schema ?? ''}
        onChange={(e) => onChange({ contrat: entry.contrat, operation: entry.operation, schema: e.target.value })}
      >
        <option value="">{t('flowSchemaNone')}</option>
        {shownKeys.map((key) => (
          <option key={key} value={key}>
            {schemas.find((s) => s.key === key)?.name ?? key}
          </option>
        ))}
      </select>
      {entry.schema ? (
        <select
          className="input"
          aria-label={t('flowSchemaVersionOf', { schema: entry.schema })}
          value={entry.version ?? ''}
          onChange={(e) => onChange({ ...entry, version: e.target.value })}
        >
          <option value="">{t('flowSchemaLatest')}</option>
          {shownVersions.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      ) : null}
    </>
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
