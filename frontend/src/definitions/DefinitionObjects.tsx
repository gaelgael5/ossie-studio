import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoObjectSummary, DefinitionObjectLink } from '../apiClient'
import { IconButton } from '../components/IconButton'
import { cartoObjectPath } from '../cartographie/ObjectsTab'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { asciiLower } from '../slug'
import { DEFINITIONS_QUERY } from './DefinitionsPage'
import { definitionPath } from './paths'

// Relier une définition à des objets de la cartographie (epic b4ec4298, ticket 8b25f7c6).
// Sur la fiche de la définition, la rubrique « Objets concernés » : tout type, relations
// comprises ; en édition, on en ajoute (recherche par nom ou clé, type affiché) et on en
// retire. Sur la fiche d'un objet, la rubrique « Définitions » : celles qui le citent.
// On relie depuis la définition seulement (hors ticket : relier depuis l'objet).

const SHOWN = 8

/** Un objet cité : son nom (lien vers sa fiche), son type, sa clé ; introuvable s'il a disparu. */
function ObjectItem({ link }: { link: DefinitionObjectLink }) {
  const { t } = useTranslation()
  if (link.found === null) return <span className="mono">{link.ref}</span>
  if (!link.found) {
    return (
      <>
        <span className="mono">{link.ref}</span>{' '}
        <span className="badge badge-warn">{t('definitionObjectMissing')}</span>
      </>
    )
  }
  return (
    <>
      <Link to={cartoObjectPath(link.ref)}>{link.name || link.key}</Link>{' '}
      <span className="carto-layer-chip">{link.type_title}</span> <span className="pill carto-key">{link.key}</span>
      {link.relation ? <span className="muted small"> · {t('definitionObjectRelation')}</span> : null}
    </>
  )
}

/** La rubrique « Objets concernés », en lecture. */
export function DefinitionObjectsReading({ objects }: { objects: DefinitionObjectLink[] }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-section" aria-label={t('definitionObjects')}>
      <h2 className="carto-detail-title">{t('definitionObjects')}</h2>
      {objects.length === 0 ? <p className="muted">{t('definitionObjectsNone')}</p> : null}
      {objects.length > 0 ? (
        <ul className="carto-model-uses">
          {objects.map((o) => (
            <li key={o.ref}>
              <ObjectItem link={o} />
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

function linkOf(o: CartoObjectSummary): DefinitionObjectLink {
  return { ref: o.ref, type: o.type, key: o.key, type_title: o.type_title, name: o.name, relation: o.is_relation, found: true }
}

/** La rubrique « Objets concernés », en édition : retirer, et ajouter par une recherche. */
export function DefinitionObjectsEditor({
  spaceId,
  branchId,
  value,
  onChange,
}: {
  spaceId: string
  branchId: string
  value: DefinitionObjectLink[]
  onChange: (next: DefinitionObjectLink[]) => void
}) {
  const { t } = useTranslation()
  // Chercher un objet demande de lire la cartographie DANS cet espace ; sans ce droit (ou
  // tant qu'il n'est pas lu), on retire seulement.
  const canSearch = useSpaceCapabilities(spaceId).can('cartographie:read')
  const [search, setSearch] = useState('')
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
    enabled: canSearch,
  })
  const needle = asciiLower(search.trim())
  const taken = new Set(value.map((v) => v.ref))
  const results = needle
    ? (objects.data?.objects ?? [])
        .filter((o) => !taken.has(o.ref) && (asciiLower(o.name).includes(needle) || asciiLower(o.key).includes(needle)))
        .slice(0, SHOWN)
    : []
  return (
    <div className="field">
      <span className="field-label">{t('definitionObjects')}</span>
      {value.length === 0 ? <p className="muted small">{t('definitionObjectsNone')}</p> : null}
      {value.length > 0 ? (
        <ul className="carto-model-uses">
          {value.map((o) => (
            <li key={o.ref}>
              <ObjectItem link={o} />{' '}
              <IconButton
                icon="remove"
                plain
                label={t('definitionObjectRemove', { name: o.name || o.ref })}
                onClick={() => onChange(value.filter((v) => v.ref !== o.ref))}
              />
            </li>
          ))}
        </ul>
      ) : null}
      {canSearch ? (
        <>
          <input
            type="search"
            className="input"
            aria-label={t('definitionObjectSearch')}
            placeholder={t('definitionObjectSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {needle && objects.data && results.length === 0 ? (
            <p className="muted small">{t('definitionObjectNoMatch')}</p>
          ) : null}
          {results.length > 0 ? (
            <ul className="carto-model-uses" aria-label={t('definitionObjectResults')}>
              {results.map((o) => (
                <li key={o.ref}>
                  <button
                    type="button"
                    className="btn-link"
                    onClick={() => {
                      onChange([...value, linkOf(o)])
                      setSearch('')
                    }}
                  >
                    {t('definitionObjectAdd', { name: o.name || o.key })}
                  </button>{' '}
                  <span className="carto-layer-chip">{o.type_title}</span> <span className="pill carto-key">{o.key}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

/** Sur la fiche d'un objet de la cartographie : les définitions qui le citent. Absente
 *  sans `definitions:read` ou s'il n'y en a aucune. */
export function ObjectDefinitionsSection({
  spaceId,
  branchId,
  objectRef,
}: {
  spaceId: string
  branchId: string
  objectRef: string
}) {
  const { t } = useTranslation()
  const allowed = useSpaceCapabilities(spaceId).can('definitions:read')
  const citing = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, 'object', objectRef],
    queryFn: () => api.listDefinitions(spaceId, branchId, { object: objectRef }),
    enabled: allowed,
  })
  const definitions = citing.data?.definitions ?? []
  if (!allowed || definitions.length === 0) return null
  return (
    <section className="panel carto-section" aria-label={t('definitionsOfObject')}>
      <h2 className="carto-detail-title">{t('definitionsOfObject')}</h2>
      <ul className="carto-model-uses">
        {definitions.map((d) => (
          <li key={d.key}>
            <Link to={definitionPath(d.key)}>{d.term}</Link>
            {d.excerpt ? <div className="muted small">{d.excerpt}</div> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
