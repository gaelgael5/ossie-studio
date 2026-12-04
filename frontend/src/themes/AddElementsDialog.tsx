import { useEffect, useState } from 'react'
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ThemeCandidate, ThemeDetail, ThemeElementType, ThemeReference } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { DialogFoot, DialogForm } from '../documentation/dialogs'
import { errorMessages } from '../errors'
import { ElementIcon } from './ElementIcon'
import { useThemesRefresh } from './dialogs'
import { THEMES_QUERY } from './paths'

// La fenêtre « Ajouter » de l'écran d'un thème (ticket eae7f3df). Gael : « J'ai une fenêtre
// qui apparaît dans laquelle je peux rechercher des objets de tous types. Je les coche et
// les objets apparaissent dans des répertoires par types. »
// Une seule recherche porte sur tous les types ; les résultats sont rangés par type, comme
// les répertoires du thème. Ce qui est coché le reste d'une recherche à l'autre : on peut
// chercher plusieurs fois avant de valider. Un élément déjà dans le thème est coché et
// grisé.

/** Le temps laissé à la frappe avant de chercher. */
const SEARCH_DELAY_MS = 250

function keyOf(reference: ThemeReference): string {
  return `${reference.type}:${reference.id}`
}

function useDelayed(value: string, delay: number): string {
  const [delayed, setDelayed] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setDelayed(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return delayed
}

export function AddElementsDialog({
  spaceId,
  branchId,
  theme,
  onClose,
}: {
  spaceId: string
  branchId: string
  theme: ThemeDetail
  onClose: () => void
}) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const [text, setText] = useState('')
  const query = useDelayed(text.trim(), SEARCH_DELAY_MS)
  // Aucun type choisi : tous.
  const [kinds, setKinds] = useState<ThemeElementType[]>([])
  const [picked, setPicked] = useState<ReadonlyMap<string, ThemeReference>>(new Map())
  const found = useQuery({
    queryKey: [THEMES_QUERY, 'candidats', spaceId, branchId, theme.slug, query, kinds],
    queryFn: () => api.searchThemeCandidates(spaceId, branchId, theme.slug, query, kinds),
    placeholderData: keepPreviousData,
  })
  const add = useMutation({
    mutationFn: () => api.addThemeReferences(spaceId, branchId, theme.slug, [...picked.values()]),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  const toggle = (candidate: ThemeCandidate) =>
    setPicked((current) => {
      const next = new Map(current)
      const key = keyOf(candidate)
      if (next.has(key)) next.delete(key)
      else next.set(key, { type: candidate.type, id: candidate.id })
      return next
    })
  const toggleKind = (kind: ThemeElementType) =>
    setKinds((current) => (current.includes(kind) ? current.filter((k) => k !== kind) : [...current, kind]))
  const types = found.data?.types ?? []
  const groups = (found.data?.groups ?? []).filter((group) => group.elements.length > 0)
  return (
    <DialogForm title={t('themeAddTitle', { label: theme.label })} onClose={onClose} onSubmit={() => add.mutate()}>
      <p className="muted small theme-add-intro">{t('themeAddIntro')}</p>
      <input
        type="search"
        className="input"
        aria-label={t('themeAddSearch')}
        placeholder={t('themeAddSearch')}
        value={text}
        onChange={(e) => setText(e.target.value)}
        // Entrée dans la recherche ne valide pas l'ajout : on valide par le bouton.
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.preventDefault()
        }}
        autoFocus
      />
      {types.length > 1 ? (
        <div className="row theme-add-types" role="group" aria-label={t('themeAddTypes')}>
          <button
            type="button"
            className={`curation-chip${kinds.length === 0 ? ' active' : ''}`}
            aria-pressed={kinds.length === 0}
            onClick={() => setKinds([])}
          >
            {t('themeAddAllTypes')}
          </button>
          {types.map((type) => {
            const on = kinds.includes(type)
            return (
              <button
                key={type}
                type="button"
                className={`curation-chip${on ? ' active' : ''}`}
                aria-pressed={on}
                onClick={() => toggleKind(type)}
              >
                {t(`themeTypeDirectory.${type}`)}
              </button>
            )
          })}
        </div>
      ) : null}
      <div className="theme-add-results" role="region" aria-label={t('themeAddResults')} aria-busy={found.isFetching}>
        {found.isLoading ? <p className="muted">{t('loading')}</p> : null}
        {found.isSuccess && groups.length === 0 ? (
          <p className="empty-note">{t(query || kinds.length > 0 ? 'themeAddNoMatch' : 'themeAddNothing')}</p>
        ) : null}
        {groups.map((group) => (
          <fieldset key={group.type} className="theme-add-group">
            <legend>
              {t(`themeTypeDirectory.${group.type}`)} <span className="muted small">{group.total}</span>
            </legend>
            <ul className="theme-add-list">
              {group.elements.map((candidate) => {
                const key = keyOf(candidate)
                return (
                  <li key={key}>
                    <label className={`theme-add-row${candidate.in_theme ? ' is-in-theme' : ''}`}>
                      <input
                        type="checkbox"
                        checked={candidate.in_theme || picked.has(key)}
                        disabled={candidate.in_theme}
                        onChange={() => toggle(candidate)}
                      />
                      <ElementIcon element={candidate} decorative />
                      <span className="theme-add-title">{candidate.title}</span>
                      {candidate.object_type_title ? (
                        <span className="muted small theme-add-kind">{candidate.object_type_title}</span>
                      ) : null}
                      <span className="mono muted small theme-add-id">{candidate.id}</span>
                      {candidate.in_theme ? <span className="badge badge-muted">{t('themeAddAlready')}</span> : null}
                    </label>
                  </li>
                )
              })}
            </ul>
            {group.total > group.elements.length ? (
              <p className="muted small">{t('themeAddMore', { shown: group.elements.length, total: group.total })}</p>
            ) : null}
          </fieldset>
        ))}
      </div>
      <ErrorList
        messages={[found.error, add.error].flatMap((error) => (error ? errorMessages(t, error) : []))}
      />
      <p className="muted small theme-add-count" role="status">
        {t('themeAddSelected', { count: picked.size })}
      </p>
      <DialogFoot
        busy={add.isPending}
        busyText={t('themeAdding')}
        submitText={t('themeAddSubmit')}
        disabled={picked.size === 0}
        onClose={onClose}
      />
    </DialogForm>
  )
}
