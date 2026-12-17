import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoObjectSummary, ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { ErrorList } from '../components/ErrorList'
import { GroupedPicker } from '../propertyGrid/GroupedPicker'
import type { Schema } from '../propertyGrid/controls'
import { ObjectCard } from '../cartographie/ObjectsTab'

// Propriétaire d'un contrat : un objet de la cartographie (epic 7eb448d6, ticket 1ec36a9e).
// Gael, 04/12/2026 : « l'associer à un objet de la carto comme propriétaire ». Un seul
// objet, de tout type, facultatif ; rangé « type/CLÉ » dans contrat.yaml. Le nom et le type
// viennent de la liste des objets de la cartographie (même cache que l'onglet Objets) : un
// objet disparu depuis est signalé « introuvable », jamais retiré du contrat.
//
// Ticket de0043eb (epic 672f74a7) : plus « de tout type ». Gael, 17/12/2026 : « il faut aussi
// que le owner du contrat soit cohérent avec ce paramétrage » — le choix ne propose que les
// objets des types cochés « Associable aux sources » (`x-source-owner`), et un propriétaire déjà
// en place d'un autre type est signalé, jamais retiré (le serveur ne le revérifie pas non plus).

/** Les objets de la cartographie par `type/CLÉ` ; vide sans le droit de la lire dans cet espace (le
 * propriétaire s'affiche alors par sa seule référence). */
export function useCartoObjectIndex(spaceId: string, branchId: string) {
  const readable = useSpaceCapabilities(spaceId).can('cartographie:read')
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: readable,
  })
  const index = useMemo(() => new Map((objects.data?.objects ?? []).map((o) => [o.ref, o])), [objects.data])
  return { index, list: objects.data?.objects ?? [], loaded: objects.isSuccess }
}

/** Les types « associables aux sources » (ticket de0043eb), lus dans la liste des types (même
 * cache que la cartographie) ; `loaded` faux tant qu'elle n'est pas lue, ou sans le droit de la
 * lire : rien n'est alors signalé ni filtré à tort. */
export function useSourceOwnerTypes(spaceId: string, branchId: string) {
  const readable = useSpaceCapabilities(spaceId).can('cartographie:read')
  const types = useQuery({
    queryKey: ['carto-types', spaceId, branchId],
    queryFn: () => api.listCartoTypes(spaceId, branchId),
    enabled: readable,
  })
  const allowed = useMemo(
    () => new Set((types.data?.types ?? []).filter((ty) => ty.source_owner).map((ty) => ty.slug)),
    [types.data],
  )
  return { allowed, loaded: types.isSuccess }
}

/** « Application — Portail client », ou la référence tant que l'objet n'est pas connu. */
export function ownerLabel(ref: string, found: CartoObjectSummary | undefined): string {
  return found ? `${found.type_title} — ${found.name}` : ref
}

/** Le sélecteur groupé par type (celui de la grille de propriétés) : les objets des types
 * associables aux sources (`allowed`), hors relations, libellés « CLÉ — nom », rangés sous le
 * titre de leur type. */
export function ownerSchema(objects: CartoObjectSummary[], allowed: ReadonlySet<string>): Schema {
  const elements = objects.filter((o) => !o.is_relation && allowed.has(o.type))
  return {
    type: 'string',
    enum: elements.map((o) => o.ref),
    'x-labels': Object.fromEntries(elements.map((o) => [o.ref, `${o.key} — ${o.name}`])),
    'x-groups': Object.fromEntries(elements.map((o) => [o.ref, o.type_title || o.type])),
  }
}

/**
 * Le propriétaire comme champ d'un formulaire (ticket 83d5fc46) : la fenêtre d'une source et
 * « Exposer ce contrat » le règlent avant d'enregistrer, là où la fiche d'un contrat l'écrit
 * aussitôt (`ContractOwnerSection`). Même liste (types associables aux sources, hors relations),
 * mêmes signalements. Sans lecture de la cartographie, rien d'autre ne se choisit : on garde
 * ou on retire la valeur en place, comme le serveur (`resolve_owner_unread`).
 */
export function OwnerField({
  spaceId,
  branchId,
  value,
  onChange,
  label,
  hint,
}: {
  spaceId: string
  branchId: string
  /** `type/CLÉ`, ou vide : aucun propriétaire. */
  value: string
  onChange: (next: string) => void
  label: string
  hint?: string
}) {
  const { t } = useTranslation()
  const [picking, setPicking] = useState(false)
  const readable = useSpaceCapabilities(spaceId).can('cartographie:read')
  const { index, list, loaded } = useCartoObjectIndex(spaceId, branchId)
  const sourceOwners = useSourceOwnerTypes(spaceId, branchId)
  const noType = sourceOwners.loaded && sourceOwners.allowed.size === 0
  const found = value ? index.get(value) : undefined
  const canPick = readable && !noType
  return (
    <div className="field" role="group" aria-label={label}>
      <span className="field-label">{label}</span>
      {value ? (
        <span className={found ? undefined : 'mono'}>{ownerLabel(value, found)}</span>
      ) : (
        <span className="muted">{t('ownerFieldNone')}</span>
      )}
      {value && found && sourceOwners.loaded && !sourceOwners.allowed.has(found.type) ? (
        <span className="carto-model-warn" role="status">
          {t('contratOwnerNotAllowed', { type: found.type_title || found.type })}
        </span>
      ) : null}
      {value && !found && loaded ? (
        <span className="carto-model-warn" role="status">
          {t('contratOwnerMissing', { ref: value })}
        </span>
      ) : null}
      {readable && noType ? <span className="field-hint">{t('contratOwnerNoType')}</span> : null}
      <div className="row">
        {canPick ? (
          <button type="button" className="btn btn-sm" onClick={() => setPicking((v) => !v)}>
            {value ? t('contratOwnerChange') : t('ownerFieldChoose')}
          </button>
        ) : null}
        {value ? (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setPicking(false)
              onChange('')
            }}
          >
            {t('contratOwnerRemove')}
          </button>
        ) : null}
      </div>
      {canPick && picking ? (
        // Entrée dans le filtre ne doit pas envoyer le formulaire qui contient le champ.
        <div onKeyDown={(e) => (e.key === 'Enter' ? e.preventDefault() : undefined)}>
          <GroupedPicker
            schema={ownerSchema(list, sourceOwners.allowed)}
            value={value || undefined}
            label={label}
            required
            unset=""
            onChoose={(next) => {
              if (typeof next !== 'string') return
              setPicking(false)
              onChange(next)
            }}
          />
        </div>
      ) : null}
      {hint ? <span className="field-hint">{hint}</span> : null}
    </div>
  )
}

export function ContractOwnerSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [picking, setPicking] = useState(false)
  const { index, list, loaded } = useCartoObjectIndex(spaceId, branchId)
  const sourceOwners = useSourceOwnerTypes(spaceId, branchId)
  const canEditTypes = useSpaceCapabilities(spaceId).can('cartographie:write')
  // Aucun type associable : on le dit (critère 4) au lieu d'ouvrir une liste vide muette.
  const noType = sourceOwners.loaded && sourceOwners.allowed.size === 0
  const owner = contract.owner ?? null
  const found = owner ? index.get(owner) : undefined
  // L'icône ArchiMate du type vient du catalogue (même cache que la cartographie) ; sans
  // lui, la vignette s'affiche sans icône plutôt que d'attendre.
  const catalog = useQuery({
    queryKey: ['carto-catalog'],
    queryFn: () => api.getCartoCatalog(spaceId, branchId),
    enabled: found !== undefined,
  })
  const icon = found ? catalog.data?.types.find((ty) => ty.name === found.archimate)?.icon : undefined
  const save = useMutation({
    mutationFn: (next: string | null) => api.saveContratOwner(spaceId, branchId, contract.key, next),
    onSuccess: async (saved) => {
      setPicking(false)
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
    },
  })
  return (
    <section className="panel stack stack-tight" aria-label={t('contratOwner')}>
      <h2 className="panel-label">{t('contratOwner')}</h2>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {/* Sans propriétaire : une carte en pointillés à cliquer, comme les « + Nouveau » des
          vignettes ; en lecture seule, le texte seul. */}
      {editable && noType && (owner === null || picking) ? (
        <p className="muted" role="status">
          {t('contratOwnerNoType')}{' '}
          {canEditTypes ? <Link to="/cartographie/types">{t('contratOwnerNoTypeLink')}</Link> : null}
        </p>
      ) : null}
      {owner === null && editable && !noType ? (
        <button
          type="button"
          className="carto-card carto-card-add contract-owner-card"
          disabled={save.isPending}
          onClick={() => setPicking((v) => !v)}
        >
          {t('contratOwnerAdd')}
        </button>
      ) : null}
      {owner === null && !editable ? <p className="muted">{t('contratOwnerNone')}</p> : null}
      {/* Gael, 10/12/2026 : la vignette de l'onglet Objets plutôt qu'un lien texte. Pas de
          « Relier… » ici : on relie depuis la cartographie, pas depuis un contrat. */}
      {owner !== null && found ? (
        <div className="contract-owner-card">
          <ObjectCard object={found} icon={icon} onRelate={null} />
        </div>
      ) : null}
      {/* Type décoché depuis, ou propriétaire écrit avant la règle : signalé, gardé tel quel. */}
      {owner !== null && found && sourceOwners.loaded && !sourceOwners.allowed.has(found.type) ? (
        <p className="carto-model-warn" role="status">
          {t('contratOwnerNotAllowed', { type: found.type_title || found.type })}
        </p>
      ) : null}
      {/* Objet supprimé ou renommé depuis : signalé, la référence gardée telle quelle. */}
      {owner !== null && !found && loaded ? (
        <p className="carto-model-warn" role="status">
          {t('contratOwnerMissing', { ref: owner })}
        </p>
      ) : null}
      {owner !== null && !found && !loaded ? <p className="mono">{owner}</p> : null}
      {editable && owner !== null ? (
        <div className="row">
          <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setPicking((v) => !v)}>
            {t('contratOwnerChange')}
          </button>
          <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => save.mutate(null)}>
            {t('contratOwnerRemove')}
          </button>
        </div>
      ) : null}
      {editable && picking && !noType ? (
        <GroupedPicker
          schema={ownerSchema(list, sourceOwners.allowed)}
          value={owner ?? undefined}
          label={t('contratOwner')}
          required
          unset=""
          onChoose={(next) => (typeof next === 'string' ? save.mutate(next) : undefined)}
        />
      ) : null}
    </section>
  )
}
