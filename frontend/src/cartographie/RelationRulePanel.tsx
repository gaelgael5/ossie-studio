import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoComputed, CartoRelationSide } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { ComputedField, sameComputed } from './ComputedField'
import { cartoObjectPath } from './ObjectsTab'
import { useFicheGuard } from './ficheAccess'

// Le panneau de droite d'une relation, sur la fiche d'un objet (ticket 12892431, Gael :
// « pour chaque objet cible pouvoir ajouter une règle. l'objet cible devient cliquable
// et ça affiche une propertygrid sur la droite »). Décision du 30/11 : la règle vaut
// pour cette relation seule et remplace celle du couple de types. Ce qui s'applique
// déjà (règle du couple ou du type de relation) est montré comme hérité. La règle
// s'enregistre à part de la fiche (bouton du panneau) et la relation est aussitôt
// réécrite : ses valeurs suivent.

export function RelationRulePanel({
  spaceId,
  branchId,
  relation,
  readOnly,
  lockedHint = null,
  onClose,
}: {
  spaceId: string
  branchId: string
  relation: CartoRelationSide
  readOnly: boolean
  /** Objet de la fiche verrouillé (ticket fb3e6ee5) : ses relations aussi ; boutons visibles,
   * désactivés, raison au survol. */
  lockedHint?: string | null
  onClose: () => void
}) {
  const { t } = useTranslation()
  const fiche = useFicheGuard()
  const queryClient = useQueryClient()
  const rules = useQuery({
    queryKey: ['carto-object-rules', spaceId, branchId, relation.ref],
    queryFn: () => api.getCartoObjectRules(spaceId, branchId, relation.ref),
  })
  const saved = (rules.data?.rules ?? []).filter((r) => r.origin === 'relation').map(({ property, template, mode }) => ({ property, template, mode }))
  const inherited = new Map((rules.data?.rules ?? []).filter((r) => r.origin !== 'relation').map((r) => [r.property, r]))
  const [draft, setDraft] = useState<CartoComputed[] | null>(null)
  const current = draft ?? saved
  const dirty = draft !== null && !sameComputed(draft, saved)
  const save = useMutation({
    mutationFn: () => api.saveCartoObjectRules(spaceId, branchId, relation.ref, current),
    onSuccess: async () => {
      setDraft(null)
      await Promise.all(
        ['carto-object-rules', 'carto-object', 'carto-objects', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
    },
  })
  const title = t('cartoRelRuleTitle', { relation: relation.type_title, target: relation.other.name ?? relation.other.key ?? '' })
  return (
    <aside className="panel stack carto-relation-computed" aria-label={title}>
      <div className="row carto-section-head">
        <h3 className="carto-detail-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('close')}
        </button>
      </div>
      <p className="carto-rel-computed-what">
        <strong>{t('cartoRelRuleWhat', { relation: relation.type_title, key: relation.key })}</strong>
      </p>
      <p className="muted small">{t('cartoRelRuleIntro')}</p>
      <div className="row">
        <Link to={cartoObjectPath(relation.ref)} className="link-strong small">
          {t('cartoRelRuleOpenRelation')}
        </Link>
        {relation.other.exists && relation.other.ref ? (
          // Objet d'en face non visible : la relation se montre, sa fiche à lui est refusée
          // par un toast (ticket 11e4a372, critère 3).
          <Link
            to={cartoObjectPath(relation.other.ref)}
            className="link-strong small"
            onClick={fiche.guard({ viewable: relation.other.viewable })}
          >
            {t('cartoRelRuleOpenTarget', { name: relation.other.name })}
          </Link>
        ) : null}
      </div>
      {rules.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {rules.data ? (
        <div className="pg-sheet pg-form">
          {rules.data.properties.map((property) => (
            <ComputedField
              key={property}
              property={property}
              title={property}
              inherited={inherited.get(property)}
              value={current.find((c) => c.property === property)}
              saved={saved.find((c) => c.property === property)}
              readOnly={readOnly || lockedHint !== null}
              onChange={(next) => setDraft([...current.filter((c) => c.property !== property), ...(next ? [next] : [])])}
            />
          ))}
        </div>
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn btn-sm"
            disabled={!dirty || lockedHint !== null}
            title={lockedHint ?? undefined}
            onClick={() => setDraft(null)}
          >
            {t('refCancel')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-sm btn-primary"
            busy={save.isPending}
            busyText={t('refSaveBusy')}
            disabled={!dirty || lockedHint !== null}
            title={lockedHint ?? undefined}
            onClick={() => save.mutate()}
          >
            {t('cartoRelRuleSave')}
          </BusyButton>
        </div>
      ) : null}
    </aside>
  )
}
