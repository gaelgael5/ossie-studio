import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoComputed, CartoRelationComputed } from '../apiClient'
import { BASE_FIELDS, ComputedField } from './ComputedField'

// Le panneau de droite de l'onglet Relations (ticket 692dcd89, Gael : « dans la page
// des Relations pouvoir sélectionner une relation d'une source à une cible et ajouter
// un champ calculé »). Décision du 30/11 : la valeur calculée est une propriété du
// type de relation, avec une règle par couple (type source, type cible). Les
// propriétés viennent du type de relation (lu ici) ; la règle de la propriété posée
// sur ce type, si elle existe, est montrée comme « héritée » : celle du couple
// l'emporte. Les règles s'enregistrent avec le type source.

export function RelationComputedPanel({
  spaceId,
  branchId,
  relation,
  relationTitle,
  target,
  targetTitle,
  sourceTitle,
  rules,
  saved,
  readOnly,
  problems,
  onChange,
  onClose,
}: {
  spaceId: string
  branchId: string
  relation: string
  relationTitle: string
  target: string
  targetTitle: string
  sourceTitle: string
  /** Toutes les règles par couple du type source, en mémoire. */
  rules: CartoRelationComputed[]
  saved: CartoRelationComputed[]
  readOnly: boolean
  /** Refus du serveur, par champ `relation/cible/propriété`. */
  problems: { field: string; detail: string }[]
  onChange: (next: CartoRelationComputed[]) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const relationType = useQuery({
    queryKey: ['carto-type', spaceId, branchId, relation],
    queryFn: () => api.getCartoType(spaceId, branchId, relation),
  })
  const schemaProps = Object.keys((relationType.data?.object_schema?.properties ?? {}) as Record<string, unknown>)
  const properties = [...BASE_FIELDS, ...schemaProps.filter((p) => !BASE_FIELDS.includes(p))]
  const inheritedOf = new Map((relationType.data?.computed ?? []).map((c) => [c.property, c]))
  const mine = (list: CartoRelationComputed[], property: string) =>
    list.find((r) => r.relation === relation && r.target === target && r.property === property)
  const set = (property: string, next: CartoComputed | null) =>
    onChange([
      ...rules.filter((r) => !(r.relation === relation && r.target === target && r.property === property)),
      ...(next ? [{ ...next, relation, target, property }] : []),
    ])
  return (
    <aside className="panel stack carto-relation-computed" aria-label={t('cartoRelComputedTitle', { relation: relationTitle, target: targetTitle })}>
      <div className="row carto-section-head">
        <h3 className="carto-detail-title">{t('cartoRelComputedTitle', { relation: relationTitle, target: targetTitle })}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('close')}
        </button>
      </div>
      {/* En gras (Gael, 30/11 : « dans la propertygrid ce n'est pas clair ») : ce sont
          les propriétés de la relation, pas celles des objets qu'elle relie. */}
      <p className="carto-rel-computed-what">
        <strong>{t('cartoRelComputedWhat', { source: sourceTitle, relation: relationTitle, target: targetTitle })}</strong>
      </p>
      <p className="muted small">{t('cartoRelComputedIntro')}</p>
      {relationType.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {relationType.data ? (
        <div className="pg-sheet pg-form">
          {properties.map((property) => (
            <ComputedField
              key={`${relation}/${target}/${property}`}
              property={property}
              title={property}
              inherited={inheritedOf.get(property)}
              value={mine(rules, property)}
              saved={mine(saved, property)}
              readOnly={readOnly}
              problem={problems.find((p) => p.field === `${relation}/${target}/${property}`)?.detail}
              onChange={(next) => set(property, next)}
            />
          ))}
        </div>
      ) : null}
    </aside>
  )
}
