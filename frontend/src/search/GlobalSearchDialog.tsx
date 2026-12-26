import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type GlobalSearchResponse, type GlobalSearchResult } from '../apiClient'
import { isMac } from '../imports/jsltKeys'
import { isComposing } from '../keyboard'
import { useWorkspace } from '../workspace'
import { useSession } from '../hooks'
import { MAIN_NAV, isGroup } from '../components/mainNav'
import { ABOUT_NAV, SETTINGS_NAV, settingsSectionPath } from '../components/settingsNav'
import {
  ALL,
  PAGES,
  SECTION_LABEL_KEYS,
  SERVER_SECTIONS,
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
import { Highlighted, KeyHint, KindIcon, SearchFieldIcon, SearchPanel, stepActive, useDelayed, type Kind } from './SearchPanel'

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
  const session = useSession()
  // Les récents appartiennent à la personne connectée : rangés sous son adresse.
  const person = session.data?.authenticated ? session.data.user?.email : undefined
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
  const recents = useMemo(() => readRecents(person, ws.spaceId), [person, ws.spaceId])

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
    if (target.recent) rememberRecent(person, ws.spaceId, target.recent)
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
      setActive((a) => stepActive(a, step, rows.length))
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
    // `gs-global` : la recherche globale se reconnaît à elle-même (Ctrl+K la resélectionne),
    // alors qu'un sélecteur qui reprend son apparence compte comme une autre fenêtre.
    <SearchPanel label={t('gsTitle')} className="gs-global" input={input} onClose={onClose}>
      <div className="gs-field">
        <SearchFieldIcon />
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
              newTabKeys={newTabLabel(mac)}
              onOpen={(newTab) => open(current, newTab)}
              onCopy={(url) => void copy(url)}
            />
          ) : null}
        </div>
      </div>
      <div className="gs-foot">
        <KeyHint keys={['↑', '↓']} label={t('gsKeyChoose')} />
        <KeyHint keys={['↵']} label={t('gsKeyOpen')} />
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
        <KeyHint keys={[t('gsEsc')]} label={t('gsKeyClose')} />
        {space ? (
          <span className="gs-where">{t('gsWhere', { space: space.name, branch: branch?.label ?? '' })}</span>
        ) : null}
      </div>
    </SearchPanel>
  )
}

function RowContent({ row, query, typeLabel }: { row: Row; query: string; typeLabel: (type: string) => string }) {
  const { t } = useTranslation()
  if (row.kind === 'more') return <>{t('gsMore', { count: row.count, section: row.label })}</>
  if (row.kind === 'result') {
    const r = row.result
    // Le propriétaire (un contrat, une source) : par son nom seul sur la ligne, la place est
    // courte ; le panneau de droite le donne avec le titre de son type.
    const owner = r.owner ? t('gsOwner', { owner: r.owner.name ?? r.owner.ref }) : ''
    const meta = [typeLabel(r.document_type), r.context, owner].filter(Boolean).join(' · ')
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
  newTabKeys,
  onOpen,
  onCopy,
}: {
  row: Row
  typeLabel: (type: string) => string
  sectionLabel: (key: string) => string
  copied: boolean
  blocked: boolean
  newTabKeys: string
  onOpen: (newTab: boolean) => void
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
  let owner: string | null = null
  let url: string | null
  let notes: string[] = []
  if (row.kind === 'result') {
    const r = row.result
    kind = KIND_OF[r.document_type] ?? 'doc'
    type = typeLabel(r.document_type)
    name = r.name
    trail = [sectionLabel(r.section), r.context].filter(Boolean).join(' › ')
    detail = r.path
    // « Application — Caisse », comme la fiche du contrat ; la référence seule pour qui ne
    // lit pas la cartographie.
    if (r.owner) {
      const label = r.owner.name ? [r.owner.type_title, r.owner.name].filter(Boolean).join(' — ') : r.owner.ref
      owner = t('gsOwner', { owner: label })
    }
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
      {owner ? <div className="gs-pv-owner">{owner}</div> : null}
      {notes.map((note) => (
        <p key={note} className="gs-pv-note">
          {note}
        </p>
      ))}
      <div className="gs-pv-actions">
        <button type="button" className="btn btn-sm btn-primary" disabled={!url || blocked} onClick={() => onOpen(false)}>
          {t('gsOpen')}
          <kbd className="gs-kbd gs-kbd-on-primary">{'↵'}</kbd>
        </button>
        {/* Le geste Ctrl/⌘ ↵ du pied de la fenêtre, en bouton (Gael, 18/12/2026). */}
        <button type="button" className="btn btn-sm" disabled={!url || blocked} onClick={() => onOpen(true)}>
          {t('gsOpenNewTab')}
          <kbd className="gs-kbd">{newTabKeys}</kbd>
        </button>
        {url ? (
          <button type="button" className="btn btn-sm gs-pv-copy" onClick={() => onCopy(url)}>
            {copied ? t('gsCopied') : t('gsCopyLink')}
          </button>
        ) : null}
      </div>
    </>
  )
}
