import { useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import { SearchPicker, descriptionExcerpt, type PickerItem } from '../search/SearchPicker'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useWorkspace } from '../workspace'
import { ownerLabel, useCartoObjectIndex } from './ContractOwnerSection'
import { contratPath } from './paths'

// Relation Flux → contrats (ticket 38b57b11). Gael : « c'est un array, pas une seule et
// unique valeur » ; « le contrat + commande optionnelle » ; « c'est l'utilisateur qui
// les met à la main ou un agent ». La propriété de base `contrats` d'une relation Flux,
// dans la fiche : chaque entrée montre son contrat (lien) et son opération ; on ajoute
// en choisissant un contrat, puis une opération parmi les siennes (toutes versions).
// Un contrat de fichiers (ticket 9d0054a7) n'a pas d'opération : on y choisit l'un de ses
// fichiers (toutes versions), jamais une valeur d'une colonne.

export interface FlowContractRef {
  contrat: string
  operation?: string
  /** Schéma complémentaire de cette opération (ticket 3d6e0c06), facultatif. */
  schema?: string
  /** Version du schéma ; absente = la dernière. */
  version?: string
  /** Fichier d'un contrat de fichiers (sa clé, ticket 9d0054a7), à la place de l'opération. */
  fichier?: string
}

/** L'entrée sans ses champs vides (le YAML n'écrit que ce qui est choisi). Un schéma
 * n'existe que sous une opération, une version que sous un schéma : le serveur refuse
 * sinon, l'écran ne le propose donc pas. */
function cleaned(ref: FlowContractRef): FlowContractRef {
  const out: FlowContractRef = { contrat: ref.contrat }
  if (ref.operation) out.operation = ref.operation
  else if (ref.fichier) out.fichier = ref.fichier
  if (ref.operation && ref.schema) out.schema = ref.schema
  if (ref.operation && ref.schema && ref.version) out.version = ref.version
  return out
}

function refsOf(data: unknown): FlowContractRef[] {
  return Array.isArray(data)
    ? data.filter((r): r is FlowContractRef => !!r && typeof (r as FlowContractRef).contrat === 'string')
    : []
}

/** La liste des contrats liés à un objet et son ajout (contrat, puis opération
 * facultative). Rendu dans la section « Liens » de la fiche (`cartographie/ObjectLinks.tsx`,
 * ticket 0318d40d) ; le contrôle `x-flow-contracts` de `PropertySheet` ne sert plus qu'à
 * un schéma écrit à la main qui le porterait encore.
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
  const canRead = useSpaceCapabilities(ws.spaceId).can('contrats:read')
  const [adding, setAdding] = useState(false)
  const addButton = useRef<HTMLButtonElement>(null)
  const refs = refsOf(value)
  const set = (next: FlowContractRef[]) => onChange(next.length > 0 ? next : undefined)
  const scope = canRead && ws.spaceId && ws.branchId ? { spaceId: ws.spaceId, branchId: ws.branchId } : null
  // La description de chaque contrat relié, au survol de son lien (ticket fef44da4, Gael :
  // « quand on passe la souris sur un contrat il faut afficher la description dessus »).
  // La liste des contrats est celle du sélecteur et de la page Contrats (même cache).
  const listed = useQuery({
    queryKey: ['contrats', scope?.spaceId, scope?.branchId],
    queryFn: () => api.listContrats(scope?.spaceId as string, scope?.branchId as string),
    enabled: scope !== null && refs.length > 0,
  })
  const descriptions = useMemo(
    () => new Map((listed.data?.contracts ?? []).map((c) => [c.key, descriptionExcerpt(c.description)])),
    [listed.data],
  )
  return (
    <div className="flow-contracts">
      {refs.length === 0 ? <span className="pg-empty">{t('flowContractsNone')}</span> : null}
      {refs.length > 0 ? (
        <ul className="flow-contracts-list">
          {refs.map((ref, index) => (
            <li key={`${ref.contrat}-${index}`} className="row">
              {canRead ? (
                <Link to={contratPath(ref.contrat)} className="mono" title={descriptions.get(ref.contrat) || undefined}>
                  {ref.contrat}
                </Link>
              ) : (
                <span className="mono">{ref.contrat}</span>
              )}
              {editable && scope ? (
                <EntryChoice {...scope} entry={ref} onChange={(next) => set(refs.map((r, i) => (i === index ? cleaned(next) : r)))} />
              ) : (
                <span className="muted">
                  {ref.fichier ? (
                    <>
                      {'· '}
                      <FileName scope={scope} contrat={ref.contrat} fichier={ref.fichier} />
                    </>
                  ) : ref.operation ? (
                    `· ${ref.operation}`
                  ) : (
                    t('flowContractWhole')
                  )}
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
        <>
          <button ref={addButton} type="button" className="btn btn-sm" onClick={() => setAdding(true)}>
            {t('flowContractAdd')}
          </button>
          {adding ? (
            <FlowContractPicker
              {...scope}
              linked={refs.map((r) => r.contrat)}
              onClose={(restoreFocus) => {
                setAdding(false)
                if (restoreFocus) addButton.current?.focus()
              }}
              onPick={(contrat) => {
                set([...refs, { contrat }])
                setAdding(false)
                addButton.current?.focus()
              }}
            />
          ) : null}
        </>
      ) : null}
    </div>
  )
}

function useContratDetail(spaceId: string, branchId: string, key: string, enabled = true) {
  return useQuery({
    queryKey: ['contrat', spaceId, branchId, key],
    queryFn: () => api.getContrat(spaceId, branchId, key),
    enabled,
  })
}

/** Le second niveau d'une entrée : l'opération (et son schéma) d'un contrat d'API, ou le
 *  fichier d'un contrat de fichiers (ticket 9d0054a7). Changer d'opération ou de fichier
 *  repart de l'entrée seule : le schéma est rattaché à l'ancienne opération. */
function EntryChoice({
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
  const detail = useContratDetail(spaceId, branchId, entry.contrat)
  // Rien tant que le format n'est pas connu : sinon le choix d'opération s'afficherait
  // un instant avant celui du fichier.
  if (detail.isPending) return null
  if (detail.data?.format === 'fichiers' || entry.fichier) {
    return <FileChoice entry={entry} files={detail.data?.files ?? []} onChange={(fichier) => onChange({ contrat: entry.contrat, fichier })} />
  }
  return (
    <>
      <OperationChoice spaceId={spaceId} branchId={branchId} entry={entry} onChange={(operation) => onChange({ contrat: entry.contrat, operation })} />
      {entry.operation ? <SchemaChoice spaceId={spaceId} branchId={branchId} entry={entry} onChange={onChange} /> : null}
    </>
  )
}

/** Le fichier d'une entrée : ceux de son contrat de fichiers, toutes versions confondues,
 *  nommés ; vide = contrat entier. Un fichier enregistré absent du contrat reste proposé
 *  (par sa clé), pour ne pas l'effacer en silence : le serveur le signale. */
function FileChoice({
  entry,
  files,
  onChange,
}: {
  entry: FlowContractRef
  files: { key: string; name: string }[]
  onChange: (fichier: string) => void
}) {
  const { t } = useTranslation()
  const shown = entry.fichier && !files.some((f) => f.key === entry.fichier) ? [{ key: entry.fichier, name: entry.fichier }, ...files] : files
  return (
    <select className="input" aria-label={t('flowFileOf', { key: entry.contrat })} value={entry.fichier ?? ''} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('flowFileWholeOption')}</option>
      {shown.map((f) => (
        <option key={f.key} value={f.key}>
          {f.name}
        </option>
      ))}
    </select>
  )
}

/** Le nom du fichier cité, lu sur le contrat ; sa clé quand le contrat n'est pas lisible
 *  ici ou que le fichier en a disparu. */
function FileName({ scope, contrat, fichier }: { scope: { spaceId: string; branchId: string } | null; contrat: string; fichier: string }) {
  const detail = useContratDetail(scope?.spaceId ?? '', scope?.branchId ?? '', contrat, scope !== null)
  return <>{detail.data?.files?.find((f) => f.key === fichier)?.name ?? fichier}</>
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
  const detail = useContratDetail(spaceId, branchId, entry.contrat)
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
  const detail = useContratDetail(spaceId, branchId, entry.contrat)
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

/** Le choix d'un contrat à ajouter (ticket fef44da4). Gael, sur la fiche d'un flux : « Il
 *  est assez difficile de pouvoir choisir un contrat dans la liste. Je propose de
 *  réutiliser la fenêtre de recherche cmd + K mais avec un filtre uniquement sur les
 *  éléments possibles. » Les possibles : les contrats de l'espace moins ceux déjà reliés au
 *  flux. On cherche sur le nom, la clé, le domaine (slug et libellé) et le propriétaire
 *  (référence `type/CLÉ` et libellé, comme la page Contrats) ; choisir l'ajoute aussitôt,
 *  comme le faisait la liste déroulante. */
function FlowContractPicker({
  spaceId,
  branchId,
  linked,
  onPick,
  onClose,
}: {
  spaceId: string
  branchId: string
  linked: string[]
  onPick: (contrat: string) => void
  onClose: (restoreFocus: boolean) => void
}) {
  const { t } = useTranslation()
  const contracts = useQuery({
    queryKey: ['contrats', spaceId, branchId],
    queryFn: () => api.listContrats(spaceId, branchId),
  })
  const owners = useCartoObjectIndex(spaceId, branchId).index
  const items: PickerItem[] = useMemo(() => {
    const taken = new Set(linked)
    return (contracts.data?.contracts ?? [])
      .filter((c) => !taken.has(c.key))
      .map((c) => {
        const owner = c.owner ? ownerLabel(c.owner, owners.get(c.owner)) : null
        const domain = c.domain_label || c.domain
        return {
          id: c.key,
          name: c.name || c.key,
          meta: [c.key, t(`contratFormatLabel.${c.format}`, { defaultValue: c.format }), domain, owner],
          searchable: [c.key, c.domain, c.domain_label, c.owner, owner],
          description: c.description,
        }
      })
  }, [contracts.data, linked, owners, t])
  return (
    <SearchPicker
      title={t('flowContractPickerTitle')}
      placeholder={t('flowContractPickerPlaceholder')}
      kind="ctr"
      items={items}
      loading={contracts.isPending}
      failed={contracts.isError}
      emptyText={t((contracts.data?.contracts.length ?? 0) > 0 ? 'flowContractPickerAllLinked' : 'flowContractPickerNone')}
      pickLabel={t('flowContractPickerPick')}
      onPick={onPick}
      onClose={onClose}
    />
  )
}
