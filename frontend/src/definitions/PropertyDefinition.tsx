import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { DefinitionPropertyLink } from '../apiClient'
import { Combobox } from '../components/Combobox'
import type { ComboOption } from '../components/Combobox'
import { useSession } from '../hooks'
import type { PropertySettings } from '../propertyGrid/valueKinds'
import { useWorkspace } from '../workspace'
import { DEFINITIONS_QUERY } from './DefinitionsPage'
import { definitionPath } from './paths'

// Une propriété d'un type de la cartographie renvoie à une définition du glossaire (epic
// b4ec4298, ticket 0a62d480). Le renvoi est un réglage de la propriété : la clé de la
// définition sous `definition`, dans la section `proprietes` du fichier d'extension du
// type (jamais dans son JSON Schema), enregistrée avec le type. L'Inspecteur le règle ;
// la fiche des objets montre, à côté du libellé, un petit lien vers la définition (son
// terme en infobulle) ; la fiche de la définition liste les propriétés qui y renvoient.
// Sans `definitions:read`, rien n'est montré dans les fiches.

/** La clé du réglage dans la section `proprietes`. */
export const DEFINITION_SETTING = 'definition'

/** La définition à laquelle renvoie une propriété ('' : aucune). */
export function definitionOf(entry: PropertySettings | undefined): string {
  const value = entry?.[DEFINITION_SETTING]
  return typeof value === 'string' ? value : ''
}

/** Les réglages d'une propriété avec ce renvoi ('' : retiré), les autres réglages gardés. */
export function withDefinition(entry: PropertySettings | undefined, key: string): PropertySettings {
  const next: PropertySettings = { ...(entry ?? {}) }
  if (key) next[DEFINITION_SETTING] = key
  else delete next[DEFINITION_SETTING]
  return next
}

function useCanRead(): boolean {
  return sessionCapabilities(useSession().data).includes('definitions:read')
}

/** Tout le glossaire de la branche (une seule lecture, partagée par les lignes d'une fiche). */
function useGlossary(spaceId: string | null, branchId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'glossary'],
    queryFn: () => api.listDefinitions(spaceId ?? '', branchId ?? ''),
    enabled: enabled && Boolean(spaceId && branchId),
  })
}

/** À côté du libellé d'une propriété, dans la fiche d'un objet : un petit lien vers la
 *  définition, son terme en infobulle et pour les lecteurs d'écran. Rien sans
 *  `definitions:read`, ni pour une définition absente du glossaire (supprimée). */
export function PropertyDefinitionLink({ definitionKey }: { definitionKey: string }) {
  const { t } = useTranslation()
  const { spaceId, branchId } = useWorkspace()
  const allowed = useCanRead()
  const glossary = useGlossary(spaceId, branchId, allowed && definitionKey !== '')
  if (!allowed) return null
  const definition = glossary.data?.definitions.find((d) => d.key === definitionKey)
  if (!definition) return null
  const tip = definition.excerpt ? `${definition.term} : ${definition.excerpt}` : definition.term
  return (
    <Link
      className="pg-definition-link"
      to={definitionPath(definition.key)}
      aria-label={t('propertyDefinitionLink', { term: definition.term })}
      title={tip}
      onClick={(e) => e.stopPropagation()}
    >
      {'≝'}
    </Link>
  )
}

/** Le réglage « Définition » d'une propriété, dans l'Inspecteur d'un type : une
 *  définition du glossaire (recherche par terme ou synonyme), ou aucune. */
export function DefinitionSetting({
  value,
  saved,
  readOnly,
  onChange,
}: {
  value: string
  /** La valeur enregistrée : une valeur qui en diffère porte le trait « modifié ». */
  saved: string
  readOnly: boolean
  onChange: (key: string) => void
}) {
  const { t } = useTranslation()
  const id = useId()
  const { spaceId, branchId } = useWorkspace()
  const allowed = useCanRead()
  const glossary = useGlossary(spaceId, branchId, allowed)
  const list = glossary.data?.definitions ?? []
  const current = list.find((d) => d.key === value)
  const options: ComboOption[] = [
    { value: '', label: t('propertyDefinitionNone') },
    ...list.map((d) => ({ value: d.key, label: d.synonyms.length ? `${d.term} (${d.synonyms.join(', ')})` : d.term })),
  ]
  // Un renvoi vers une définition supprimée reste affiché (et retirable).
  if (value && !current && glossary.isSuccess) options.push({ value, label: t('propertyDefinitionMissing', { key: value }) })
  return (
    <div className={`field${value !== saved ? ' pg-changed' : ''}`}>
      {allowed ? (
        <>
          <label className="field-label" htmlFor={id}>
            {t('propertyDefinition')}
          </label>
          <Combobox
            id={id}
            options={options}
            value={value}
            onChange={onChange}
            placeholder={t('propertyDefinitionNone')}
            filterPlaceholder={t('propertyDefinitionSearch')}
            emptyText={t('propertyDefinitionNoMatch')}
            moreText={(count) => t('propertyDefinitionMore', { count })}
            busy={glossary.isPending}
            busyText={t('propertyDefinitionLoading')}
            disabled={readOnly}
          />
          {current ? (
            <Link className="small" to={definitionPath(current.key)}>
              {t('propertyDefinitionOpen', { term: current.term })}
            </Link>
          ) : null}
        </>
      ) : (
        <>
          <span className="field-label">{t('propertyDefinition')}</span>
          <span className="mono">{value || t('propertyDefinitionNone')}</span>
        </>
      )}
      <span className="field-hint">{t('propertyDefinitionHint')}</span>
    </div>
  )
}

/** « Propriétés qui y renvoient », sur la fiche d'une définition : type › propriété, vers
 *  la page du type. Rien s'il n'y en a pas. */
export function DefinitionPropertiesReading({ properties }: { properties: DefinitionPropertyLink[] }) {
  const { t } = useTranslation()
  if (properties.length === 0) return null
  return (
    <section className="panel carto-section" aria-label={t('definitionProperties')}>
      <h2 className="carto-detail-title">{t('definitionProperties')}</h2>
      <ul className="carto-model-uses">
        {properties.map((p) => (
          <li key={`${p.type}/${p.property}`}>
            <Link to={`/cartographie/types/${encodeURIComponent(p.type)}`}>
              {p.type_title} › {p.property}
            </Link>
            {p.property_title ? <span className="muted small"> ({p.property_title})</span> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
