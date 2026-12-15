import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'
import { api, sessionCapabilities } from '../apiClient'
import type { DefinitionProblem, DefinitionSummary } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useSession } from '../hooks'
import { useWorkspace } from '../workspace'
import { DEFINITIONS_QUERY, NEW_DEFINITION_PATH, definitionPath } from './paths'

// Section « Définitions » (epic « Définitions d'entreprise » b4ec4298, ticket 2b3be079).
// Gael : « ajouter une section pour gérer les définitions d'entreprise ». Le glossaire
// métier de l'espace : tous les termes, triés par terme (le serveur les trie) ; la
// recherche porte sur le terme, les synonymes et le texte, sans casse ni accents (faite
// par le serveur, la même règle que l'unicité) ; filtre par domaine. Conventions des
// listes : « + Nouvelle définition » en haut à droite, une ligne cliquable ouvre la fiche.

export { DEFINITIONS_QUERY }

export function DefinitionsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('definitionsTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}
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
  const editable = sessionCapabilities(useSession().data).includes('definitions:write')
  const [search, setSearch] = useState('')
  const [domain, setDomain] = useState('')
  const q = search.trim()
  const list = useQuery({
    queryKey: [DEFINITIONS_QUERY, spaceId, branchId, q, domain],
    queryFn: () => api.listDefinitions(spaceId, branchId, { q, domain }),
    placeholderData: (previous) => previous,
  })
  const data = list.data
  const definitions = data?.definitions ?? []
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
              <span className="carto-object-count">{t('definitionsCount', { count: data.total })}</span>
            </div>
          </div>
          {definitions.length === 0 ? <p className="empty-note">{t('definitionsNone')}</p> : null}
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
                  </tr>
                </thead>
                <tbody>
                  {definitions.map((d) => (
                    <DefinitionRow key={d.key} definition={d} onOpen={() => navigate(definitionPath(d.key))} />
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

function DefinitionRow({ definition, onOpen }: { definition: DefinitionSummary; onOpen: () => void }) {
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
    </tr>
  )
}
