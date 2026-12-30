import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { api } from '../apiClient'
import type { CartoObjectColumn, DefinitionProblem, DefinitionSummary } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { useWorkspace } from '../workspace'
import { DEFINITIONS_QUERY, NEW_DEFINITION_PATH, definitionPath } from './paths'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { ColumnCell, ColumnsMenu, FilterChips, FilterEditor, propertyChoices } from '../cartographie/ObjectFilters'
import { type Condition, compareColumn, prune } from '../cartographie/objectFilters'
import {
  type DefinitionsView,
  filterDefinitions,
  knownDefinitionValues,
  readDefinitionsView,
  useDefinitionColumns,
  writeDefinitionsView,
} from './definitionColumns'

// Section « Définitions » (epic « Définitions d'entreprise » b4ec4298, ticket 2b3be079).
// Gael : « ajouter une section pour gérer les définitions d'entreprise ». Le glossaire
// métier de l'espace : tous les termes, triés par terme (le serveur les trie) ; la
// recherche porte sur le terme, les synonymes et le texte, sans casse ni accents (faite
// par le serveur, la même règle que l'unicité) ; filtre par domaine. Conventions des
// listes : « + Nouvelle définition » en haut à droite, une ligne cliquable ouvre la fiche.
//
// Ticket ab5251cb : les propriétés ajoutées aux définitions (modèle des Réglages, ticket
// 9e8b6b9c) en colonnes et en filtres, avec les fenêtres « Colonnes » et « Filtres » de la
// liste des objets de la cartographie. Sans propriété ajoutée, ni l'une ni l'autre ne
// s'affiche : la liste est celle d'avant le ticket.

export { DEFINITIONS_QUERY }

export function DefinitionsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('definitionsTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return <DefinitionsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

export function definitionProblemText(t: ReturnType<typeof useTranslation>['t'], p: DefinitionProblem): string {
  return translateError(t, { error: p.code, error_args: p.args })
}

function DefinitionsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const editable = useSpaceCapabilities(spaceId).can('definitions:write')
  const [search, setSearch] = useState('')
  const [domain, setDomain] = useState('')
  const q = search.trim()
  const list = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, q, domain],
    queryFn: () => api.listDefinitions(spaceId, branchId, { q, domain }),
    placeholderData: (previous) => previous,
  })
  const data = list.data
  const extra = useDefinitionColumns(spaceId, branchId)
  const properties = useMemo(() => extra.data?.properties ?? [], [extra.data])
  const values = useMemo(() => extra.data?.values ?? {}, [extra.data])
  const [saved, setSaved] = useState<DefinitionsView>(readDefinitionsView)
  const remember = (next: Partial<DefinitionsView>) => {
    const view = { ...saved, ...next }
    setSaved(view)
    writeDefinitionsView(view)
  }
  // Une propriété renommée ou retirée du modèle fait tomber sa colonne et son filtre, sans
  // erreur (critère du ticket) ; tant que le modèle n'est pas lu, rien n'est appliqué.
  const known = useMemo(() => new Set(properties.map((p) => p.name)), [properties])
  const columns = extra.data
    ? prune(saved.columns, known)
        .map((name) => properties.find((p) => p.name === name))
        .filter((p): p is CartoObjectColumn => p !== undefined)
    : []
  const filters = extra.data ? prune(saved.filters, known) : []
  const setFilters = (next: Condition[]) => remember({ filters: next })
  const all = useMemo(() => propertyChoices(properties), [properties])
  // Tri sur une colonne ajoutée, comme dans la liste des objets ; sans tri choisi, l'ordre
  // du serveur (par terme) reste.
  const [columnSort, setColumnSort] = useState<{ prop: string; dir: 1 | -1 } | null>(null)
  const filtered = filterDefinitions(data?.definitions ?? [], filters, values)
  const definitions =
    columnSort && known.has(columnSort.prop)
      ? [...filtered].sort((a, b) => compareColumn(values[a.key]?.[columnSort.prop], values[b.key]?.[columnSort.prop], columnSort.dir))
      : filtered
  return (
    <main>
      <div className="row page-head">
        <h1 className="page-title">{t('definitionsTitle')}</h1>
        {editable ? (
          <Link to={NEW_DEFINITION_PATH} className="btn btn-primary">
            {t('definitionNew')}
          </Link>
        ) : null}
      </div>
      <p className="muted">{t('definitionsIntro')}</p>
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {(data?.problems ?? []).length > 0 ? (
        <ul className="carto-model-warn">
          {data!.problems.map((p) => (
            <li key={`${p.path}-${p.code}`}>
              <span className="mono">{p.path}</span> — {definitionProblemText(t, p)}
            </li>
          ))}
        </ul>
      ) : null}
      {data && data.total === 0 ? (
        <div className="empty-note">
          <p>{editable ? t('definitionsEmpty') : t('definitionsEmptyReadOnly')}</p>
          {editable ? (
            <Link to={NEW_DEFINITION_PATH} className="btn btn-primary">
              {t('definitionCreateFirst')}
            </Link>
          ) : null}
        </div>
      ) : null}
      {data && data.total > 0 ? (
        <>
          <div className="panel carto-filters carto-object-filters">
            <div className="carto-filter-row">
              <input
                type="search"
                className="input carto-object-search"
                aria-label={t('definitionsSearch')}
                placeholder={t('definitionsSearch')}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <select
                className="select"
                aria-label={t('definitionDomain')}
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
              >
                <option value="">{t('definitionsAllDomains')}</option>
                {data.domains.map((d) => (
                  <option key={d.slug} value={d.slug}>
                    {d.label}
                  </option>
                ))}
                {/* Valeurs écrites avant le ticket 16148981, absentes de la cartographie. */}
                {(data.unknown_domains ?? []).map((d) => (
                  <option key={`unknown:${d}`} value={d}>
                    {t('definitionDomainUnknown', { domain: d })}
                  </option>
                ))}
              </select>
              {properties.length > 0 ? (
                <>
                  <FilterEditor all={all} suggest={(prop) => knownDefinitionValues(prop, values)} onAdd={(c) => setFilters([...filters, c])} />
                  <ColumnsMenu
                    properties={properties}
                    columns={columns.map((c) => c.name)}
                    onChange={(next) => remember({ columns: next })}
                  />
                </>
              ) : null}
              <span className="carto-object-count">{t('definitionsCount', { count: data.total })}</span>
            </div>
            <FilterChips conditions={filters} all={all} onRemove={(i) => setFilters(filters.filter((_, j) => j !== i))} />
          </div>
          {definitions.length === 0 ? (
            <div className="empty-note">
              {t('definitionsNone')}
              {filters.length > 0 ? (
                <button type="button" className="btn btn-sm" onClick={() => setFilters([])}>
                  {t('cartoFiltersClear')}
                </button>
              ) : null}
            </div>
          ) : null}
          {definitions.length > 0 ? (
            <div className="table-wrap">
              <table className="table" aria-label={t('definitionsTitle')}>
                <thead>
                  <tr>
                    <th>{t('definitionTerm')}</th>
                    <th>{t('definitionSynonyms')}</th>
                    <th>{t('definitionDomain')}</th>
                    <th>{t('definitionText')}</th>
                    <th>{t('definitionOwner')}</th>
                    {columns.map((c) => (
                      <th key={c.name} aria-sort={columnSort?.prop === c.name ? (columnSort.dir === 1 ? 'ascending' : 'descending') : 'none'}>
                        <button
                          type="button"
                          className="btn-link"
                          onClick={() =>
                            setColumnSort((cur) =>
                              cur?.prop === c.name ? { prop: c.name, dir: cur.dir === 1 ? -1 : 1 } : { prop: c.name, dir: 1 },
                            )
                          }
                        >
                          {c.title}
                          {columnSort?.prop === c.name ? (columnSort.dir === 1 ? ' ▲' : ' ▼') : ''}
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {definitions.map((d) => (
                    <DefinitionRow
                      key={d.key}
                      definition={d}
                      columns={columns}
                      values={values[d.key]}
                      onOpen={() => navigate(definitionPath(d.key))}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      ) : null}
    </main>
  )
}

function DefinitionRow({
  definition,
  columns,
  values,
  onOpen,
}: {
  definition: DefinitionSummary
  columns: CartoObjectColumn[]
  values: Record<string, unknown> | undefined
  onOpen: () => void
}) {
  const { t } = useTranslation()
  return (
    // Toute la ligne ouvre la fiche (convention des listes) ; le lien reste pour le
    // clavier et le clic milieu.
    <tr
      className="row-clickable"
      tabIndex={0}
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('a')) return
        onOpen()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && e.target === e.currentTarget) onOpen()
      }}
    >
      <td>
        <Link className="link-strong" to={definitionPath(definition.key)}>
          {definition.term}
        </Link>
        {definition.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {definition.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        {definition.problems.length > 0 ? (
          <div className="text-danger small">{t('definitionProblemsCount', { count: definition.problems.length })}</div>
        ) : null}
      </td>
      <td>{definition.synonyms.join(', ')}</td>
      <td>
        {definition.domain_label}
        {definition.domain && !definition.domain_slug ? (
          <span className="muted small"> ({t('definitionDomainAbsent')})</span>
        ) : null}
      </td>
      <td className="muted small">{definition.excerpt}</td>
      <td>{definition.owner}</td>
      {/* Sans valeur : une cellule vide, comme dans la liste des objets. */}
      {columns.map((c) => (
        <td key={c.name}>
          <ColumnCell column={c} value={values?.[c.name]} />
        </td>
      ))}
    </tr>
  )
}
