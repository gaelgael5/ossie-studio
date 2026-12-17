import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type GlobalSearchResponse, type GlobalSearchResult } from '../apiClient'
import { isMac } from '../imports/jsltKeys'
import { isComposing } from '../keyboard'
import { useWorkspace } from '../workspace'
import { MAIN_NAV, isGroup } from '../components/mainNav'
import { ABOUT_NAV, SETTINGS_NAV, settingsSectionPath } from '../components/settingsNav'
import {
  ALL,
  PAGES,
  SECTION_LABEL_KEYS,
  SERVER_SECTIONS,
  highlight,
  isServerSection,
  matchPages,
  newTabLabel,
  readRecents,
  rememberRecent,
  type PageEntry,
  type RecentItem,
  type Scope,
  type ServerSection,
} from './globalSearch'

type Can = (capability?: string | string[]) => boolean

/** Le temps laissé à la frappe avant de chercher. */
const SEARCH_DELAY_MS = 150
/** Résultats montrés par section quand toutes le sont ; une section seule en montre plus. */
const GROUP_SIZE = 3
const SECTION_LIMIT = 50

// Les capacités qui ouvrent une section, avant la première réponse du serveur (qui dit
// ensuite lesquelles la personne lit vraiment dans l'espace).
const SECTION_CAPABILITIES: Record<ServerSection, string[]> = {
  cartographie: ['cartographie:read', 'themes:read'],
  contrats: ['contrats:read'],
  referentiels: ['referentiels:read'],
  definitions: ['definitions:read'],
  documentation: ['documentation:read'],
  collecte: ['sources:read', 'curation:read'],
  gouvernance: ['governance:read'],
}

type Row =
  | { kind: 'result'; id: string; result: GlobalSearchResult }
  | { kind: 'page'; id: string; page: PageEntry }
  | { kind: 'recent'; id: string; recent: RecentItem }
  | { kind: 'more'; id: string; scope: Scope; count: number; label: string }

interface Group {
  id: string
  title: string
  count?: number
  rows: Row[]
  note?: string
}

function useDelayed(value: string, delay: number): string {
  const [delayed, setDelayed] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setDelayed(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return delayed
}

/** Les pages de l'application que la personne peut ouvrir, avec le menu qui les contient. */
function usePages(can: Can): PageEntry[] {
  const { t } = useTranslation()
  return useMemo(() => {
    const pages: PageEntry[] = []
    for (const entry of MAIN_NAV) {
      if (isGroup(entry)) {
        for (const item of entry.items) {
          if (item.to && can(item.capability)) pages.push({ key: item.key, name: t(item.key), trail: t(entry.key), url: item.to })
        }
      } else if (entry.to && can(entry.capability)) {
        pages.push({ key: entry.key, name: t(entry.key), trail: '', url: entry.to })
      }
    }
    for (const item of SETTINGS_NAV) {
      if (!can(item.capability)) continue
      const url = item.section ? settingsSectionPath(item.section) : item.to
      pages.push({ key: item.key, name: t(item.key), trail: t('navSettings'), url })
    }
    for (const item of ABOUT_NAV) {
      if (item.to && can(item.capability)) pages.push({ key: item.key, name: t(item.key), trail: t('navAbout'), url: item.to })
    }
    return pages
  }, [can, t])
}

function sameResult(a: GlobalSearchResult, b: GlobalSearchResult): boolean {
  return a.document_type === b.document_type && JSON.stringify(a.identity) === JSON.stringify(b.identity)
}

// --- Les pictogrammes, par famille de document --------------------------------------------

type Kind = 'obj' | 'mod' | 'proc' | 'ctr' | 'ref' | 'doc' | 'src' | 'tag' | 'page'

const KIND_OF: Record<string, Kind> = {
  carto_objet: 'obj',
  carto_type: 'obj',
  carto_modele: 'mod',
  sequence: 'mod',
  processus: 'proc',
  decision: 'proc',
  theme: 'doc',
  theme_document: 'doc',
  contrat: 'ctr',
  contrat_document: 'ctr',
  referentiel_modele: 'ref',
  referentiel_valeur: 'ref',
  definition: 'ref',
  documentation: 'doc',
  source: 'src',
  domaine: 'src',
  dataset: 'src',
  tag: 'tag',
  classification: 'tag',
  certification: 'tag',
}

const KIND_PATHS: Record<Kind, ReactNode> = {
  obj: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="1.5" />
      <path d="M3 9.5h18" />
    </>
  ),
  mod: (
    <>
      <circle cx="6" cy="7" r="2.5" />
      <circle cx="18" cy="7" r="2.5" />
      <circle cx="12" cy="18" r="2.5" />
      <path d="M8.5 7h7M7.3 9.2l3.5 6.6M16.7 9.2l-3.5 6.6" />
    </>
  ),
  proc: <path d="M3 8.5h10V5l8 7-8 7v-3.5H3z" />,
  ctr: (
    <path d="M9 4C7 4 6.5 5 6.5 7v2.5C6.5 11 5.5 12 4 12c1.5 0 2.5 1 2.5 2.5V17c0 2 .5 3 2.5 3M15 4c2 0 2.5 1 2.5 3v2.5c0 1.5 1 2.5 2.5 2.5-1.5 0-2.5 1-2.5 2.5V17c0 2-.5 3-2.5 3" />
  ),
  ref: (
    <>
      <path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z" />
      <path d="M5 19.5A1.5 1.5 0 0 0 6.5 21H19M9 8h6" />
    </>
  ),
  doc: (
    <>
      <path d="M6 3h8l4 4v14H6z" />
      <path d="M14 3v4h4M9 12h6M9 16h6" />
    </>
  ),
  src: (
    <>
      <ellipse cx="12" cy="6" rx="7" ry="2.5" />
      <path d="M5 6v12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5V6M5 12c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5" />
    </>
  ),
  tag: (
    <>
      <path d="M3 12V4h8l10 10-8 8z" />
      <circle cx="7.5" cy="8.5" r="1.5" />
    </>
  ),
  page: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="1.5" />
      <path d="M3 8h18M7 12h6" />
    </>
  ),
}

function KindIcon({ kind, large }: { kind: Kind; large?: boolean }) {
  return (
    <span className={`gs-ic gs-k-${kind}${large ? ' gs-ic-large' : ''}`} aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        {KIND_PATHS[kind]}
      </svg>
    </span>
  )
}

function Highlighted({ text, query }: { text: string; query: string }) {
  return (
    <>
      {highlight(text, query).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
    </>
  )
}

/**
 * La fenêtre de la recherche globale (maquettes « Recherche globale ») : le champ, les
 * puces des sections, la liste des résultats groupés par section et l'aperçu de l'élément
 * choisi. Les documents viennent du serveur (`/recherche`), les pages de l'application et
 * les éléments récemment ouverts de l'écran.
 */
export function GlobalSearchDialog({
  can,
  asked,
  onClose,
}: {
  can: Can
  asked: number
  onClose: (restoreFocus: boolean) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const ws = useWorkspace()
  const mac = isMac()
  const listId = useId()
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState<Scope>(ALL)
  const [active, setActive] = useState(0)
  const [copied, setCopied] = useState(false)
  const delayed = useDelayed(query.trim(), SEARCH_DELAY_MS)
  const ready = !!ws.spaceId && !!ws.branchId
  const serverScope = isServerSection(scope) ? scope : null

  // Ouverte (ou redemandée par Ctrl+K) : le champ prend le clavier, son texte sélectionné.
  useEffect(() => {
    input.current?.focus()
    input.current?.select()
  }, [asked])

  const searched = useQuery({
    queryKey: ['global-search', ws.spaceId, ws.branchId, delayed, serverScope],
    queryFn: () =>
      api.globalSearch(
        ws.spaceId as string,
        ws.branchId as string,
        delayed,
        serverScope ? { section: serverScope, limit: SECTION_LIMIT } : { limit: GROUP_SIZE + 1 },
      ),
    enabled: ready && delayed.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  })
  const response: GlobalSearchResponse | undefined = delayed && ready ? searched.data : undefined

  const pages = usePages(can)
  const matchedPages = useMemo(() => (delayed ? matchPages(pages, delayed) : []), [pages, delayed])
  const recents = useMemo(() => readRecents(ws.spaceId), [ws.spaceId])

  const sectionLabel = useCallback((key: string) => t(SECTION_LABEL_KEYS[key as ServerSection] ?? key), [t])
  const typeLabel = useCallback((type: string) => t(`gsType.${type}`, { defaultValue: type }), [t])

  // Les puces : celles des sections que le serveur dit lisibles, sinon d'après les droits.
  const chips: { scope: Scope; label: string; count?: number }[] = useMemo(() => {
    const sections = response
      ? response.sections.map((s) => ({ key: s.key as ServerSection, total: s.total as number | undefined }))
      : SERVER_SECTIONS.filter((s) => ready && can(SECTION_CAPABILITIES[s])).map((key) => ({ key, total: undefined }))
    const counted = !!delayed
    return [
      { scope: ALL, label: t('gsAll'), count: counted && response ? response.total + matchedPages.length : undefined },
      ...sections.map((s) => ({ scope: s.key, label: sectionLabel(s.key), count: counted ? s.total : undefined })),
      { scope: PAGES, label: t('gsPages'), count: counted ? matchedPages.length : undefined },
    ]
  }, [response, ready, can, delayed, matchedPages.length, t, sectionLabel])
  const usable = chips.filter((c) => c.scope === scope || c.count === undefined || c.count > 0)

  const groups: Group[] = useMemo(() => {
    if (!delayed) {
      return recents.length > 0
        ? [{ id: 'recent', title: t('gsRecent'), rows: recents.map((recent, i) => ({ kind: 'recent', id: `recent-${i}`, recent })) }]
        : []
    }
    if (scope === PAGES) {
      return [{ id: 'pages', title: t('gsPages'), count: matchedPages.length, rows: matchedPages.map((page) => ({ kind: 'page', id: `page-${page.key}`, page })) }]
    }
    if (serverScope) {
      const section = response?.sections.find((s) => s.key === serverScope)
      if (!section) return []
      const byType = new Map<string, GlobalSearchResult[]>()
      for (const result of section.results) byType.set(result.document_type, [...(byType.get(result.document_type) ?? []), result])
      const out: Group[] = [...byType.entries()].map(([type, results]) => ({
        id: `type-${type}`,
        title: typeLabel(type),
        count: results.length,
        rows: results.map((result, i) => ({ kind: 'result', id: `${type}-${i}`, result })),
      }))
      if (out.length > 0 && section.total > section.results.length) {
        out[out.length - 1].note = t('gsTruncated', { shown: section.results.length, total: section.total })
      }
      return out
    }
    const out: Group[] = []
    const best = response?.best ?? null
    const bestPage = !best && matchedPages.length > 0 ? matchedPages[0] : null
    if (best) out.push({ id: 'best', title: t('gsBest'), rows: [{ kind: 'result', id: 'best', result: best }] })
    if (bestPage) out.push({ id: 'best', title: t('gsBest'), rows: [{ kind: 'page', id: 'best', page: bestPage }] })
    for (const section of response?.sections ?? []) {
      const rest = section.results.filter((r) => !best || !sameResult(r, best))
      const shown = rest.slice(0, GROUP_SIZE)
      if (shown.length === 0) continue
      const hidden = section.total - shown.length - (section.results.length - rest.length)
      const rows: Row[] = shown.map((result, i) => ({ kind: 'result', id: `${section.key}-${i}`, result }))
      if (hidden > 0) {
        rows.push({ kind: 'more', id: `${section.key}-more`, scope: section.key as Scope, count: hidden, label: sectionLabel(section.key) })
      }
      out.push({ id: section.key, title: sectionLabel(section.key), count: section.total, rows })
    }
    const restPages = matchedPages.filter((p) => p !== bestPage)
    if (restPages.length > 0) {
      const rows: Row[] = restPages.slice(0, GROUP_SIZE).map((page) => ({ kind: 'page', id: `page-${page.key}`, page }))
      if (restPages.length > GROUP_SIZE) {
        rows.push({ kind: 'more', id: 'pages-more', scope: PAGES, count: restPages.length - GROUP_SIZE, label: t('gsPages') })
      }
      out.push({ id: 'pages', title: t('gsPages'), count: matchedPages.length, rows })
    }
    return out
  }, [delayed, scope, serverScope, response, matchedPages, recents, t, sectionLabel, typeLabel])

  const rows = useMemo(() => groups.flatMap((g) => g.rows), [groups])
  const current = rows[Math.min(active, rows.length - 1)] as Row | undefined

  // Une nouvelle recherche ou un autre filtre : le premier élément est choisi.
  useEffect(() => {
    setActive(0)
    setCopied(false)
  }, [delayed, scope, response])

  const targetOf = (row: Row): { url: string | null; recent: RecentItem | null; blocked: boolean } => {
    if (row.kind === 'result') {
      const r = row.result
      return {
        url: r.url,
        blocked: r.viewable === false,
        recent: r.url ? { kind: 'document', name: r.name, url: r.url, documentType: r.document_type, context: r.context } : null,
      }
    }
    if (row.kind === 'page') {
      return { url: row.page.url, blocked: false, recent: { kind: 'page', name: row.page.name, url: row.page.url, context: row.page.trail } }
    }
    if (row.kind === 'recent') return { url: row.recent.url, blocked: false, recent: row.recent }
    return { url: null, blocked: false, recent: null }
  }

  const open = (row: Row | undefined, newTab: boolean) => {
    if (!row) return
    if (row.kind === 'more') {
      setScope(row.scope)
      input.current?.focus()
      return
    }
    const target = targetOf(row)
    if (!target.url || target.blocked) return
    if (target.recent) rememberRecent(ws.spaceId, target.recent)
    if (newTab) {
      window.open(target.url, '_blank', 'noopener')
      return
    }
    onClose(false)
    navigate(target.url)
  }

  const spaceSlug = ws.spaces.find((s) => s.id === ws.spaceId)?.slug
  const linkOf = (url: string) => {
    const withSpace = spaceSlug ? `${url}${url.includes('?') ? '&' : '?'}espace=${encodeURIComponent(spaceSlug)}` : url
    return `${window.location.origin}${withSpace}`
  }
  const copy = async (url: string) => {
    try {
      await navigator.clipboard.writeText(linkOf(url))
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const cycleScope = (step: number) => {
    const at = usable.findIndex((c) => c.scope === scope)
    const next = usable[(at + step + usable.length) % usable.length]
    if (next) setScope(next.scope)
  }

  const onFieldKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (isComposing(e)) return
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      if (rows.length === 0) return
      const step = e.key === 'ArrowDown' ? 1 : -1
      setActive((a) => (Math.min(a, rows.length - 1) + step + rows.length) % rows.length)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      open(current, e.ctrlKey || e.metaKey)
    } else if (e.key === 'Tab') {
      e.preventDefault()
      cycleScope(e.shiftKey ? -1 : 1)
    } else if (e.key === 'Backspace' && query === '' && scope !== ALL) {
      e.preventDefault()
      setScope(ALL)
    }
  }

  const onPanelKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      onClose(true)
    } else if (e.key === 'Tab' && e.target !== input.current) {
      // Le clavier reste dans la fenêtre : Tab revient au champ.
      e.preventDefault()
      input.current?.focus()
    }
  }

  // L'élément choisi reste visible dans la liste.
  useEffect(() => {
    if (!current) return
    document.getElementById(`${listId}-${current.id}`)?.scrollIntoView?.({ block: 'nearest' })
  }, [current, listId])

  // Le compte suit le filtre : celui de la puce choisie.
  // Sans espace choisi, seules les pages sont cherchées.
  const total = chips.find((c) => c.scope === scope)?.count ?? (delayed && !ready ? matchedPages.length : null)
  const status = !delayed
    ? ''
    : ready && searched.isFetching && !response
      ? t('gsSearching')
      : total !== null
        ? t('gsCount', { count: total })
        : ''
  const space = ws.spaces.find((s) => s.id === ws.spaceId)
  const branch = ws.branches.find((b) => b.id === ws.branchId)
  const scopeChip = scope !== ALL ? chips.find((c) => c.scope === scope) : undefined

  return (
    <div className="gs-backdrop" onMouseDown={() => onClose(true)}>
      <div
        className="gs-panel"
        role="dialog"
        aria-modal="true"
        aria-label={t('gsTitle')}
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onPanelKey}
      >
        <div className="gs-field">
          <svg className="gs-field-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <circle cx="10.5" cy="10.5" r="6.5" />
            <path d="M15.5 15.5L21 21" />
          </svg>
          {scopeChip ? (
            <button
              type="button"
              className="gs-scope"
              title={t('gsScopeRemove', { section: scopeChip.label })}
              aria-label={t('gsScopeRemove', { section: scopeChip.label })}
              onClick={() => {
                setScope(ALL)
                input.current?.focus()
              }}
            >
              {scopeChip.label}
              <span aria-hidden="true">{' ×'}</span>
            </button>
          ) : null}
          <input
            ref={input}
            className="gs-input"
            type="text"
            role="combobox"
            aria-expanded={rows.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={current ? `${listId}-${current.id}` : undefined}
            aria-label={t('gsTitle')}
            placeholder={t('gsPlaceholder')}
            title={t('searchSyntaxHint')}
            value={query}
            spellCheck={false}
            autoComplete="off"
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onFieldKey}
          />
          {status ? <span className="gs-count" role="status">{status}</span> : null}
          <kbd className="gs-kbd">{t('gsEsc')}</kbd>
        </div>
        <div className="gs-chips" role="group" aria-label={t('gsFilters')}>
          {chips.map((chip) => {
            const off = chip.count === 0 && chip.scope !== scope
            return (
              <button
                key={chip.scope}
                type="button"
                className={`gs-chip${chip.scope === scope ? ' on' : ''}${off ? ' off' : ''}`}
                aria-pressed={chip.scope === scope}
                disabled={off}
                tabIndex={-1}
                onClick={() => {
                  setScope(chip.scope)
                  input.current?.focus()
                }}
              >
                {chip.label}
                {chip.count !== undefined ? <span className="gs-chip-n">{chip.count}</span> : null}
              </button>
            )
          })}
        </div>
        <div className="gs-split">
          <div className="gs-list" id={listId} role="listbox" aria-label={t('gsResults')}>
            {!ready ? <p className="gs-note">{t('gsNoSpace')}</p> : null}
            {delayed && searched.isError ? <p className="gs-note gs-error">{t('gsFailed')}</p> : null}
            {!delayed && groups.length === 0 ? <p className="gs-note">{t('gsEmptyHint')}</p> : null}
            {/* La syntaxe des opérateurs, montrée tant que rien n'est tapé : ensuite la place
                va aux résultats, et l'info-bulle du champ la garde. */}
            {!delayed ? <p className="gs-note">{t('searchSyntaxHint')}</p> : null}
            {delayed && rows.length === 0 && (!ready || !searched.isFetching) && !searched.isError ? (
              <p className="gs-note">{t('gsNothing', { query: delayed })}</p>
            ) : null}
            {groups.map((group) => (
              <div key={group.id} role="presentation">
                <div className="gs-sec" role="presentation">
                  {group.title}
                  {group.count !== undefined ? <span>{group.count}</span> : null}
                </div>
                {group.rows.map((row) => {
                  const on = current?.id === row.id
                  const index = rows.indexOf(row)
                  return (
                    <div
                      key={row.id}
                      id={`${listId}-${row.id}`}
                      role="option"
                      aria-selected={on}
                      className={row.kind === 'more' ? `gs-more${on ? ' on' : ''}` : `gs-row${on ? ' on' : ''}`}
                      onMouseMove={() => (index !== active ? setActive(index) : undefined)}
                      onClick={(e) => open(row, e.ctrlKey || e.metaKey)}
                    >
                      <RowContent row={row} query={delayed} typeLabel={typeLabel} />
                    </div>
                  )
                })}
                {group.note ? <p className="gs-note">{group.note}</p> : null}
              </div>
            ))}
          </div>
          <div className="gs-preview">
            {current ? (
              <Preview
                row={current}
                typeLabel={typeLabel}
                sectionLabel={sectionLabel}
                copied={copied}
                blocked={targetOf(current).blocked}
                onOpen={() => open(current, false)}
                onCopy={(url) => void copy(url)}
              />
            ) : null}
          </div>
        </div>
        <div className="gs-foot">
          <span>
            <kbd className="gs-kbd">{'↑'}</kbd>
            <kbd className="gs-kbd">{'↓'}</kbd>
            {t('gsKeyChoose')}
          </span>
          <span>
            <kbd className="gs-kbd">{'↵'}</kbd>
            {t('gsKeyOpen')}
          </span>
          <span>
            <kbd className="gs-kbd">{newTabLabel(mac)}</kbd>
            {t('gsKeyNewTab')}
          </span>
          <span>
            <kbd className="gs-kbd">{'Tab'}</kbd>
            {t('gsKeyFilter')}
          </span>
          {scope !== ALL ? (
            <span>
              <kbd className="gs-kbd">{'⌫'}</kbd>
              {t('gsKeyRemoveFilter')}
            </span>
          ) : null}
          <span>
            <kbd className="gs-kbd">{t('gsEsc')}</kbd>
            {t('gsKeyClose')}
          </span>
          {space ? (
            <span className="gs-where">{t('gsWhere', { space: space.name, branch: branch?.label ?? '' })}</span>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function RowContent({ row, query, typeLabel }: { row: Row; query: string; typeLabel: (type: string) => string }) {
  const { t } = useTranslation()
  if (row.kind === 'more') return <>{t('gsMore', { count: row.count, section: row.label })}</>
  if (row.kind === 'result') {
    const r = row.result
    const meta = [typeLabel(r.document_type), r.context].filter(Boolean).join(' · ')
    return (
      <>
        <KindIcon kind={KIND_OF[r.document_type] ?? 'doc'} />
        <div className="gs-row-text">
          <div className="gs-t">
            <Highlighted text={r.name} query={query} />
          </div>
          <div className="gs-m">{meta}</div>
        </div>
      </>
    )
  }
  const name = row.kind === 'page' ? row.page.name : row.recent.name
  const meta =
    row.kind === 'page'
      ? [t('gsType.page'), row.page.trail].filter(Boolean).join(' · ')
      : [row.recent.kind === 'page' ? t('gsType.page') : typeLabel(row.recent.documentType ?? ''), row.recent.context]
          .filter(Boolean)
          .join(' · ')
  const kind: Kind =
    row.kind === 'page' || row.recent.kind === 'page' ? 'page' : (KIND_OF[row.recent.documentType ?? ''] ?? 'doc')
  return (
    <>
      <KindIcon kind={kind} />
      <div className="gs-row-text">
        <div className="gs-t">
          <Highlighted text={name} query={query} />
        </div>
        <div className="gs-m">{meta}</div>
      </div>
    </>
  )
}

function Preview({
  row,
  typeLabel,
  sectionLabel,
  copied,
  blocked,
  onOpen,
  onCopy,
}: {
  row: Row
  typeLabel: (type: string) => string
  sectionLabel: (key: string) => string
  copied: boolean
  blocked: boolean
  onOpen: () => void
  onCopy: (url: string) => void
}) {
  const { t } = useTranslation()
  if (row.kind === 'more') {
    return <p className="gs-note">{t('gsMoreHint', { section: row.label })}</p>
  }
  let kind: Kind
  let type: string
  let name: string
  let trail: string
  let detail: string | null = null
  let url: string | null
  let notes: string[] = []
  if (row.kind === 'result') {
    const r = row.result
    kind = KIND_OF[r.document_type] ?? 'doc'
    type = typeLabel(r.document_type)
    name = r.name
    trail = [sectionLabel(r.section), r.context].filter(Boolean).join(' › ')
    detail = r.path
    url = r.url
    notes = [
      r.match === 'identity' ? t('gsMatchIdentity') : '',
      // Le contenu cherché d'une définition, ce sont ses autres noms.
      r.match === 'content' ? t(r.document_type === 'definition' ? 'gsMatchOtherName' : 'gsMatchContent') : '',
      r.viewable === false ? t('gsNotViewable') : '',
    ].filter(Boolean)
  } else if (row.kind === 'page') {
    kind = 'page'
    type = t('gsType.page')
    name = row.page.name
    trail = row.page.trail
    url = row.page.url
  } else {
    const recent = row.recent
    kind = recent.kind === 'page' ? 'page' : (KIND_OF[recent.documentType ?? ''] ?? 'doc')
    type = recent.kind === 'page' ? t('gsType.page') : typeLabel(recent.documentType ?? '')
    name = recent.name
    trail = recent.context ?? ''
    url = recent.url
  }
  return (
    <>
      <div className="gs-pv-head">
        <KindIcon kind={kind} large />
        <div>
          <div className="gs-pv-type">{type}</div>
          <div className="gs-pv-title">{name}</div>
        </div>
      </div>
      {trail ? <div className="gs-pv-trail">{trail}</div> : null}
      {detail ? <div className="gs-pv-path">{detail}</div> : null}
      {notes.map((note) => (
        <p key={note} className="gs-pv-note">
          {note}
        </p>
      ))}
      <div className="gs-pv-actions">
        <button type="button" className="btn btn-primary" disabled={!url || blocked} onClick={onOpen}>
          {t('gsOpen')}
          <kbd className="gs-kbd gs-kbd-on-primary">{'↵'}</kbd>
        </button>
        {url ? (
          <button type="button" className="btn" onClick={() => onCopy(url)}>
            {copied ? t('gsCopied') : t('gsCopyLink')}
          </button>
        ) : null}
      </div>
    </>
  )
}
