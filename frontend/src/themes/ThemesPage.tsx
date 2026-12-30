import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { api } from '../apiClient'
import type { ThemeSummary } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { errorMessages } from '../errors'
import { asciiLower } from '../slug'
import { useWorkspace } from '../workspace'
import { StateBadges, problemText } from './ThemePage'
import { NewThemeDialog } from './dialogs'
import { THEMES_QUERY, themePath, themeSlugOfPath } from './paths'
import { useThemesFilter } from './view'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Menu « Thèmes » (epic « Thèmes — des répertoires thématiques de raccourcis vers la
// cartographie et la documentation », ticket eae7f3df). Gael : « Je vais dans thèmes, je
// fais ajouter et je rentre un label, ça préremplit le slug et une description. Quand je
// fais valider ça m'amène dans le thème. »
// La liste des thèmes en vignettes (label, description, ce qu'ils contiennent), un filtre
// texte porté par l'URL, et « Nouveau thème ».

/** Tous les mots cherchés se lisent dans le label, la description ou le slug. */
function matches(theme: ThemeSummary, text: string): boolean {
  const words = asciiLower(text).split(/\s+/).filter(Boolean)
  const haystack = asciiLower(`${theme.label} ${theme.description} ${theme.slug}`)
  return words.every((word) => haystack.includes(word))
}

export function ThemesPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('themesTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  return <ThemesScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function ThemesScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const editable = useSpaceCapabilities(spaceId).can('themes:write')
  const [text, setText] = useThemesFilter()
  const [creating, setCreating] = useState(false)
  const list = useQuery({
    queryKey: [THEMES_QUERY, spaceId, branchId],
    queryFn: () => api.listThemes(spaceId, branchId),
  })
  const themes = list.data?.themes ?? []
  const problems = list.data?.problems ?? []
  const shown = themes.filter((theme) => matches(theme, text))
  const filtered = text.trim() !== ''
  const empty = list.isSuccess && themes.length === 0
  const create = editable ? (
    <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
      {t('themeNew')}
    </button>
  ) : null
  return (
    <main className="themes-space">
      <div className="row page-head">
        <h1 className="page-title">{t('themesTitle')}</h1>
        {empty ? null : <div className="row page-actions">{create}</div>}
      </div>
      <p className="muted">{t('themesIntro')}</p>
      <ErrorList messages={list.error ? errorMessages(t, list.error) : []} />
      {problems.length > 0 ? (
        <ul className="carto-model-warn" aria-label={t('themesProblems')}>
          {problems.map((p) => {
            const slug = themeSlugOfPath(p.path)
            return (
              <li key={`${p.path}-${p.code}-${JSON.stringify(p.args)}`}>
                <span className="mono">{p.path}</span> — {problemText(t, p)}
                {slug && !themes.some((theme) => theme.slug === slug) ? (
                  <>
                    {' '}
                    <Link to={themePath(slug)}>{t('themesProblemOpen')}</Link>
                  </>
                ) : null}
              </li>
            )
          })}
        </ul>
      ) : null}
      {list.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {empty ? (
        <div className="empty-note doc-empty">
          <p>{t(editable ? 'themesEmpty' : 'themesEmptyReadOnly')}</p>
          {create}
        </div>
      ) : null}
      {themes.length > 0 ? (
        <>
          <div className="panel carto-filters carto-object-filters">
            <div className="carto-filter-row">
              <input
                type="search"
                className="input carto-object-search"
                aria-label={t('themesSearch')}
                placeholder={t('themesSearch')}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
              <span className="carto-object-count" role="status">
                {filtered
                  ? t('themesCountFiltered', { count: themes.length, shown: shown.length })
                  : t('themesCount', { count: themes.length })}
              </span>
            </div>
          </div>
          {shown.length === 0 ? (
            <div className="empty-note doc-no-match">
              <p>{t('themesNoMatch')}</p>
              <button type="button" className="btn btn-sm" onClick={() => setText('')}>
                {t('themeClearFilter')}
              </button>
            </div>
          ) : null}
          <ul className="carto-grid themes-grid" aria-label={t('themesTitle')}>
            {shown.map((theme) => (
              <li key={theme.slug} className="themes-grid-item">
                <ThemeCard theme={theme} />
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {creating ? (
        <NewThemeDialog
          spaceId={spaceId}
          branchId={branchId}
          onClose={() => setCreating(false)}
          onCreated={(created) => navigate(themePath(created.slug))}
        />
      ) : null}
    </main>
  )
}

function ThemeCard({ theme }: { theme: ThemeSummary }) {
  const { t } = useTranslation()
  return (
    <article className="carto-card carto-card-link carto-object-card themes-card">
      <Link to={themePath(theme.slug)} className="carto-card-cover" aria-label={theme.label} />
      <div className="carto-object-head">
        <h2 className="carto-card-title">{theme.label}</h2>
        <StateBadges state={theme.state} />
      </div>
      <div className="row">
        <span className="pill carto-key">{theme.slug}</span>
      </div>
      {theme.description ? <p className="muted themes-card-description">{theme.description}</p> : null}
      <div className="carto-chips">
        <span className="carto-prop-chip">{t('themeCountElements', { count: theme.references })}</span>
        {theme.documents > 0 ? (
          <span className="carto-prop-chip">{t('themeCountLocalDocuments', { count: theme.documents })}</span>
        ) : null}
      </div>
    </article>
  )
}
