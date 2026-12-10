import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import type { CartoObjectSummary, ContratDetail } from '../apiClient'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { ErrorList } from '../components/ErrorList'
import { GroupedPicker } from '../propertyGrid/GroupedPicker'
import type { Schema } from '../propertyGrid/controls'
import { ObjectCard } from '../cartographie/ObjectsTab'

// Propriétaire d'un contrat : un objet de la cartographie (epic 7eb448d6, ticket 1ec36a9e).
// Gael, 04/12/2026 : « l'associer à un objet de la carto comme propriétaire ». Un seul
// objet, de tout type, facultatif ; rangé « type/CLÉ » dans contrat.yaml. Le nom et le type
// viennent de la liste des objets de la cartographie (même cache que l'onglet Objets) : un
// objet disparu depuis est signalé « introuvable », jamais retiré du contrat.

/** Les objets de la cartographie par `type/CLÉ` ; vide sans le droit de la lire (le
 * propriétaire s'affiche alors par sa seule référence). */
export function useCartoObjectIndex(spaceId: string, branchId: string) {
  const session = useSession()
  const readable = sessionCapabilities(session.data).includes('cartographie:read')
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: readable,
  })
  const index = useMemo(() => new Map((objects.data?.objects ?? []).map((o) => [o.ref, o])), [objects.data])
  return { index, list: objects.data?.objects ?? [], loaded: objects.isSuccess }
}

/** « Application — Portail client », ou la référence tant que l'objet n'est pas connu. */
export function ownerLabel(ref: string, found: CartoObjectSummary | undefined): string {
  return found ? `${found.type_title} — ${found.name}` : ref
}

/** Le sélecteur groupé par type (celui de la grille de propriétés) : les objets, hors
 * relations, libellés « CLÉ — nom », rangés sous le titre de leur type. */
export function ownerSchema(objects: CartoObjectSummary[]): Schema {
  const elements = objects.filter((o) => !o.is_relation)
  return {
    type: 'string',
    enum: elements.map((o) => o.ref),
    'x-labels': Object.fromEntries(elements.map((o) => [o.ref, `${o.key} — ${o.name}`])),
    'x-groups': Object.fromEntries(elements.map((o) => [o.ref, o.type_title || o.type])),
  }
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
      {owner === null && editable ? (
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
      {editable && picking ? (
        <GroupedPicker
          schema={ownerSchema(list)}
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
