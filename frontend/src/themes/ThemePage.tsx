import { Suspense, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '../apiClient'
import type { ThemeDetail, ThemeElement, ThemeLocalDocument, ThemeProblem, ThemeReference } from '../apiClient'
import { NEW_OBJECT_PATH } from '../cartographie/ObjectsTab'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { Icon } from '../components/IconButton'
import type { MarkdownEditorHandle } from '../components/MarkdownEditor'
import { MarkdownView } from '../components/MarkdownView'
import { NoBranchNote } from '../components/NoBranchNote'
import { NoSpaceNote } from '../components/NoSpaceNote'
import { DirectoryIcon, ThemeLocalIcon } from '../documentation/NatureIcon'
import { ApiRequestError, errorMessages, translateError } from '../errors'
import { useKindRights } from '../kindRights'
import { lazyChunk } from '../lazyChunk'
import { OriginBack, useHere, withOrigin } from '../navigation/origin'
import { UnsavedProvider, useSaveShortcut, useUnsaved } from '../referentiels/unsaved'
import { useWorkspace } from '../workspace'
import { useOpenedDocument } from '../search/recents'
import { AddElementsDialog } from './AddElementsDialog'
import { type CreateKind, CreateElementDialog, CreateMenu, type DialogKind, creatableKinds } from './CreateElement'
import { ElementIcon } from './ElementIcon'
import { ElementLink } from './ElementLink'
import {
  DeleteThemeDialog,
  EditThemeDialog,
  RemoveElementDialog,
  RemoveLocalDocumentDialog,
  useThemesRefresh,
} from './dialogs'
import { type ThemeGroup, type ThemeRow, themeGroups, themeSize } from './groups'
import { THEMES_PATH, THEMES_QUERY, THEME_PARAM, themePath } from './paths'
import { DOC_PARAM, useThemeView } from './view'
import { type ThemePreviews, ThemeTiles, useThemePreviews } from './ThemeTiles'
import { useSpaceCapabilities } from '../spaceCapabilities'

// L'écran d'un thème (epic « Thèmes », ticket eae7f3df). Gael : « Quand je fais valider ça
// m'amène dans le thème. J'ai la possibilité de faire ajouter grâce à un bouton en haut.
// […] Je les coche et les objets apparaissent dans des répertoires par types. »
// Les éléments du thème sont rangés dans un répertoire par type ; un clic sur un élément
// ouvre son écran propre (`ElementLink`). « Retirer du thème » efface le lien, jamais
// l'élément. Un document local au thème, lui, se lit et se rédige ici : il n'a pas d'autre
// écran. « Créer » (ticket 628de858) crée un élément de chaque catégorie à sa place
// habituelle et l'ajoute au thème (`CreateElement`).
// La vue (filtre, répertoires repliés, document local ouvert) est portée par l'URL.

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

/** L'identifiant du document local en cours de rédaction, pour la garde des modifications
 *  non enregistrées. */
export const THEME_DOCUMENT_EDITOR_ID = 'themes.document'
// Le document ouvert est dans le paramètre `doc` d'une adresse qui garde le même chemin :
// déclaré à la garde de sortie, « Précédent » vers un autre document pose la question au
// lieu d'abandonner la rédaction (ticket 633ea4ea, comme la Documentation au ticket
// 0820f4ac). Les autres paramètres (filtre, replis, affichage) ne la posent pas.
const LEAVE_PARAMS = [DOC_PARAM]

/** Les thèmes qu'on n'a pas su lire : ils ne s'ouvrent pas, ils se suppriment. */
const UNREADABLE = ['theme_unreadable', 'theme_manifest_missing']

type Dialog =
  | { kind: 'add' | 'edit' | 'delete' }
  | { kind: 'remove'; element: ThemeElement }
  | { kind: 'removeLocal'; document: ThemeLocalDocument }

export function problemText(t: ReturnType<typeof useTranslation>['t'], problem: ThemeProblem): string {
  return translateError(t, { error: problem.code, error_args: problem.args })
}

export function StateBadges({ state }: { state: 'created' | 'modified' | null }) {
  const { t } = useTranslation()
  return (
    <>
      {state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
      {state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
    </>
  )
}

export function ThemePage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const { slug = '' } = useParams()
  if (!ws.spaceId || !ws.branchId) {
    return (
      <main>
        <h1 className="page-title">{t('themesTitle')}</h1>
        {ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <NoSpaceNote />}
      </main>
    )
  }
  // Sans ce registre, `useUnsaved` de l'éditeur ne déclarait rien : ni la garde de sortie
  // ni Ctrl+S n'agissaient dans un thème (ticket 633ea4ea ; même montage que la Documentation).
  return (
    <UnsavedProvider>
      <ThemeScreen key={slug} spaceId={ws.spaceId} branchId={ws.branchId} slug={slug} />
    </UnsavedProvider>
  )
}

function ThemeScreen({ spaceId, branchId, slug }: { spaceId: string; branchId: string; slug: string }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const capabilities = useSpaceCapabilities(spaceId).caps
  const can = useKindRights(spaceId)
  const editable = capabilities.includes('themes:write')
  const [view, setView] = useThemeView()
  const [dialog, setDialog] = useState<Dialog | null>(null)
  // « Créer » : la catégorie dont la fenêtre est ouverte, et le document local tout juste
  // créé, qui s'ouvre dans l'éditeur.
  const [creating, setCreating] = useState<DialogKind | null>(null)
  const [fresh, setFresh] = useState('')
  const here = useHere()
  const refresh = useThemesRefresh()
  // L'élément est enregistré à sa place : le thème reçoit sa référence. Un refus est dit
  // ici (l'élément existe, il reste à l'ajouter).
  const attach = useMutation({
    mutationFn: (reference: ThemeReference) => api.addThemeReferences(spaceId, branchId, slug, [reference]),
    onSuccess: () => refresh(),
  })
  const query = useQuery({
    queryKey: [THEMES_QUERY, 'theme', spaceId, branchId, slug],
    queryFn: () => api.getTheme(spaceId, branchId, slug),
    // Un thème absent ou illisible ne le sera pas moins à la deuxième lecture.
    retry: (count, error) => !(error instanceof ApiRequestError && error.status < 500 && error.status > 0) && count < 2,
  })
  const theme = query.data
  useOpenedDocument(spaceId, theme ? { documentType: 'theme', name: theme.label || slug, url: themePath(slug) } : null)
  const groups = useMemo(() => (theme ? themeGroups(theme, view.text) : []), [theme, view.text])
  const previews = useThemePreviews(spaceId, branchId, groups, view.layout === 'tiles')
  const closed = useMemo(() => new Set(view.closed), [view.closed])
  const where = { spaceId, branchId }
  const close = () => setDialog(null)
  const unreadable = query.error instanceof ApiRequestError && UNREADABLE.includes(query.error.body.error)

  if (!theme) {
    return (
      <main className="theme-screen">
        <OriginBack />
        <nav className="breadcrumb" aria-label={t('themeTrail')}>
          <Link to={THEMES_PATH}>{t('themesTitle')}</Link> › {slug}
        </nav>
        <h1 className="page-title">{slug}</h1>
        {query.isLoading ? <p className="muted">{t('loading')}</p> : null}
        <ErrorList messages={query.error ? errorMessages(t, query.error) : []} />
        {unreadable ? (
          <div className="empty-note doc-empty">
            <p>{t(editable ? 'themeUnreadable' : 'themeUnreadableReadOnly')}</p>
            {editable ? (
              <button type="button" className="btn btn-danger" onClick={() => setDialog({ kind: 'delete' })}>
                {t('themeDelete')}
              </button>
            ) : null}
          </div>
        ) : null}
        {dialog?.kind === 'delete' ? (
          <DeleteThemeDialog {...where} slug={slug} theme={null} onClose={close} onDeleted={() => navigate(THEMES_PATH)} />
        ) : null}
      </main>
    )
  }

  const size = themeSize(theme)
  const shown = groups.reduce((count, group) => count + group.rows.length, 0)
  const filtered = view.text.trim() !== ''
  const document = view.doc ? theme.documents.find((d) => d.slug === view.doc) : undefined
  const toggle = (type: string) =>
    setView({ closed: closed.has(type) ? view.closed.filter((c) => c !== type) : [...view.closed, type] })
  const add = editable ? (
    <button type="button" className="btn btn-primary" onClick={() => setDialog({ kind: 'add' })}>
      {t('themeAdd')}
    </button>
  ) : null
  const create = editable ? (
    <CreateMenu
      kinds={creatableKinds(capabilities, can)}
      onChoose={(kind: CreateKind) => {
        attach.reset()
        // La création d'un objet est un écran (sa fiche dépend du type) : il s'ouvre, crée
        // l'objet, l'ajoute au thème et ramène ici.
        if (kind === 'carto_objet') navigate(withOrigin(`${NEW_OBJECT_PATH}?${THEME_PARAM}=${encodeURIComponent(slug)}`, here))
        else setCreating(kind)
      }}
    />
  ) : null

  return (
    <main className="theme-screen">
      {/* Ouvert depuis un autre écran (un répertoire thématique de la Documentation) : le retour y ramène. */}
      <OriginBack />
      <nav className="breadcrumb" aria-label={t('themeTrail')}>
        <Link to={THEMES_PATH}>{t('themesTitle')}</Link> › {theme.label}
      </nav>
      <div className="row page-head">
        <div className="row theme-head">
          <h1 className="page-title">{theme.label}</h1>
          <StateBadges state={theme.state} />
        </div>
        {editable ? (
          <div className="row page-actions">
            {size > 0 ? add : null}
            {size > 0 ? create : null}
            <button type="button" className="btn" onClick={() => setDialog({ kind: 'edit' })}>
              {t('themeEdit')}
            </button>
            <button type="button" className="btn btn-danger" onClick={() => setDialog({ kind: 'delete' })}>
              {t('themeDelete')}
            </button>
          </div>
        ) : null}
      </div>
      <p className="muted small theme-meta">
        <span className="pill carto-key">{theme.slug}</span>
      </p>
      {theme.description ? <p className="theme-description">{theme.description}</p> : null}
      <ErrorList messages={query.error ? errorMessages(t, query.error) : []} />
      {attach.error ? (
        <div className="info-note theme-attach-failed" role="alert">
          <p>{t('themeCreateAttachFailed')}</p>
          <ErrorList messages={errorMessages(t, attach.error)} />
          <BusyButton
            type="button"
            className="btn btn-sm"
            busy={attach.isPending}
            busyText={t('themeCreateAttachRetrying')}
            onClick={() => attach.variables && attach.mutate(attach.variables)}
          >
            {t('themeCreateAttachRetry')}
          </BusyButton>
        </div>
      ) : null}
      {theme.problems.length > 0 ? (
        <ul className="carto-model-warn" aria-label={t('themeProblems')}>
          {theme.problems.map((p) => (
            <li key={`${p.path}-${p.code}-${JSON.stringify(p.args)}`}>
              <span className="mono">{p.path}</span> — {problemText(t, p)}
            </li>
          ))}
        </ul>
      ) : null}
      {size === 0 ? (
        <div className="empty-note doc-empty">
          <p>{t(editable ? 'themeEmpty' : 'themeEmptyReadOnly')}</p>
          <div className="row theme-empty-actions">
            {add}
            {create}
          </div>
        </div>
      ) : (
        <div className={`theme-split${view.doc ? ' theme-split-open' : ''}`}>
          <div className="panel theme-content">
            <div className="row theme-filter">
              <input
                type="search"
                className="input"
                aria-label={t('themeSearch')}
                placeholder={t('themeSearch')}
                value={view.text}
                onChange={(e) => setView({ text: e.target.value })}
              />
              <span className="muted small" role="status">
                {filtered ? t('themeCountFiltered', { count: size, shown }) : t('themeCount', { count: size })}
              </span>
              <div className="row theme-layout" role="radiogroup" aria-label={t('themeLayout')}>
                {(['tiles', 'list'] as const).map((layout) => (
                  <button
                    key={layout}
                    type="button"
                    role="radio"
                    aria-checked={view.layout === layout}
                    className={`btn btn-sm${view.layout === layout ? ' btn-primary' : ''}`}
                    onClick={() => setView({ layout })}
                  >
                    {t(`themeLayout_${layout}`)}
                  </button>
                ))}
              </div>
            </div>
            {filtered && shown === 0 ? (
              <div className="empty-note doc-no-match">
                <p>{t('themeNoMatch')}</p>
                <button type="button" className="btn btn-sm" onClick={() => setView({ text: '' })}>
                  {t('themeClearFilter')}
                </button>
              </div>
            ) : null}
            {groups.map((group) => (
              <TypeDirectory
                key={group.type}
                group={group}
                open={!closed.has(group.type)}
                onToggle={() => toggle(group.type)}
                editable={editable}
                layout={view.layout}
                previews={previews}
                openDocument={view.doc}
                onOpenDocument={(doc) => setView({ doc: doc.slug }, true)}
                onRemove={(row) =>
                  setDialog(
                    row.kind === 'element' ? { kind: 'remove', element: row.element } : { kind: 'removeLocal', document: row.document },
                  )
                }
              />
            ))}
          </div>
          {view.doc ? (
            document ? (
              <LocalDocumentPane
                key={document.slug}
                {...where}
                theme={theme}
                document={document}
                editable={editable}
                startEditing={fresh === document.slug}
                onClose={() => setView({ doc: '' }, true)}
                onRemove={() => setDialog({ kind: 'removeLocal', document })}
              />
            ) : (
              <div className="panel theme-doc-pane">
                <p className="info-note">{t('themeDocumentGone', { slug: view.doc })}</p>
                <button type="button" className="btn btn-sm" onClick={() => setView({ doc: '' })}>
                  {t('themeDocumentClose')}
                </button>
              </div>
            )
          ) : null}
        </div>
      )}
      {dialog?.kind === 'add' ? <AddElementsDialog {...where} theme={theme} onClose={close} /> : null}
      {creating ? (
        <CreateElementDialog
          {...where}
          theme={theme}
          kind={creating}
          onClose={() => setCreating(null)}
          onCreated={(reference) => attach.mutate(reference)}
          onLocalCreated={(created) => {
            setFresh(created.slug)
            setView({ doc: created.slug }, true)
          }}
        />
      ) : null}
      {dialog?.kind === 'edit' ? <EditThemeDialog {...where} theme={theme} onClose={close} /> : null}
      {dialog?.kind === 'delete' ? (
        <DeleteThemeDialog {...where} slug={slug} theme={theme} onClose={close} onDeleted={() => navigate(THEMES_PATH)} />
      ) : null}
      {dialog?.kind === 'remove' ? <RemoveElementDialog {...where} theme={theme} element={dialog.element} onClose={close} /> : null}
      {dialog?.kind === 'removeLocal' ? (
        <RemoveLocalDocumentDialog
          {...where}
          theme={theme}
          document={dialog.document}
          onClose={close}
          onDeleted={() => {
            close()
            if (view.doc === dialog.document.slug) setView({ doc: '' })
          }}
        />
      ) : null}
    </main>
  )
}

/** Un répertoire de type : son nom, ce qu'il compte, et ses éléments quand il est déplié. */
function TypeDirectory({
  group,
  open,
  onToggle,
  editable,
  layout,
  previews,
  openDocument,
  onOpenDocument,
  onRemove,
}: {
  group: ThemeGroup
  open: boolean
  onToggle: () => void
  editable: boolean
  layout: 'tiles' | 'list'
  previews: ThemePreviews
  /** Le document local ouvert (son slug), pour le marquer. */
  openDocument: string
  onOpenDocument: (document: ThemeLocalDocument) => void
  onRemove: (row: ThemeRow) => void
}) {
  const { t } = useTranslation()
  const title = t(`themeTypeDirectory.${group.type}`)
  const listId = `theme-dir-${group.type}`
  return (
    <section className="theme-dir" aria-label={title}>
      <h2 className="theme-dir-head">
        <button type="button" className="theme-dir-toggle" aria-expanded={open} aria-controls={listId} onClick={onToggle}>
          <span className="carto-tree-toggle" aria-hidden="true">
            <Icon name={open ? 'down' : 'right'} />
          </span>
          <DirectoryIcon />
          <span className="theme-dir-title">{title}</span>
          <span className="muted small theme-dir-count">{group.rows.length}</span>
        </button>
      </h2>
      {open && layout === 'tiles' ? (
        <ThemeTiles
          id={listId}
          label={title}
          group={group}
          previews={previews}
          editable={editable}
          openDocument={openDocument}
          onOpenDocument={onOpenDocument}
          onRemove={onRemove}
          stateBadges={(state) => <StateBadges state={state} />}
        />
      ) : null}
      {open && layout === 'list' ? (
        <ul id={listId} className="theme-dir-list" aria-label={title}>
          {group.rows.map((row) => (
            <li key={row.key} className={`row theme-row${row.kind === 'local' && row.document.slug === openDocument ? ' active' : ''}`}>
              {row.kind === 'element' ? (
                <ElementRow row={row} />
              ) : (
                <>
                  <ThemeLocalIcon />
                  <button
                    type="button"
                    className="btn-link theme-row-label"
                    aria-current={row.document.slug === openDocument ? 'true' : undefined}
                    onClick={() => onOpenDocument(row.document)}
                  >
                    {row.title}
                  </button>
                  <span className="mono muted small theme-row-id">{row.document.slug}</span>
                  <StateBadges state={row.document.state} />
                </>
              )}
              {editable ? (
                <button
                  type="button"
                  className="btn btn-sm theme-row-remove"
                  aria-label={t('themeRemoveLabel', { title: row.title })}
                  onClick={() => onRemove(row)}
                >
                  {t('themeRemove')}
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

/** Une référence du thème : un lien vers l'écran de l'élément ; sans lien si elle est
 *  cassée, ou si la personne n'a pas le droit de lire l'élément. */
function ElementRow({ row }: { row: Extract<ThemeRow, { kind: 'element' }> }) {
  const { t } = useTranslation()
  const { element } = row
  if (element.exists !== true) {
    const broken = element.exists === false
    return (
      <>
        <ElementIcon element={element} decorative />
        <span className="mono theme-row-label theme-row-unlinked">{element.id}</span>
        <span className={`badge ${broken ? 'badge-danger' : 'badge-muted'}`} title={t(broken ? 'themeBrokenHint' : 'themeHiddenHint')}>
          {t(broken ? 'themeBroken' : 'themeHidden')}
        </span>
      </>
    )
  }
  return (
    <>
      <ElementIcon element={element} />
      <ElementLink reference={element} className="theme-row-label">
        {row.title}
      </ElementLink>
      {element.object_type_title ? <span className="muted small theme-row-kind">{element.object_type_title}</span> : null}
      <span className="mono muted small theme-row-id">{element.id}</span>
    </>
  )
}

/** Un document local au thème : il se lit et se rédige ici, avec l'éditeur des documents
 *  de la Documentation — il n'a pas d'autre écran que celui du thème. */
function LocalDocumentPane({
  spaceId,
  branchId,
  theme,
  document,
  editable,
  startEditing,
  onClose,
  onRemove,
}: {
  spaceId: string
  branchId: string
  theme: ThemeDetail
  document: ThemeLocalDocument
  editable: boolean
  /** Un document tout juste créé s'ouvre dans l'éditeur. */
  startEditing: boolean
  onClose: () => void
  onRemove: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const refresh = useThemesRefresh()
  const detailKey = [THEMES_QUERY, 'document', spaceId, branchId, theme.slug, document.slug]
  const detail = useQuery({
    queryKey: detailKey,
    queryFn: () => api.getThemeLocalDocument(spaceId, branchId, theme.slug, document.slug),
  })
  const text = detail.data?.text ?? ''
  const [editing, setEditing] = useState(startEditing && editable)
  const [dirty, setDirty] = useState(false)
  const handle = useRef<MarkdownEditorHandle | null>(null)
  const save = useMutation({
    mutationFn: () =>
      api.updateThemeLocalDocument(spaceId, branchId, theme.slug, document.slug, handle.current?.getMarkdown() ?? text),
    onSuccess: async (saved) => {
      setDirty(false)
      setEditing(false)
      // Le thème est relu (titre, état), le texte enregistré reste celui qu'on montre.
      await refresh()
      queryClient.setQueryData(detailKey, saved)
    },
  })
  const stopEditing = () => {
    setDirty(false)
    setEditing(false)
    save.reset()
  }
  useUnsaved(
    THEME_DOCUMENT_EDITOR_ID,
    { label: document.title, dirty: editing && dirty, saveable: true, leaveParams: LEAVE_PARAMS },
    () => save.mutateAsync(),
    stopEditing,
  )
  useSaveShortcut(() => THEME_DOCUMENT_EDITOR_ID)
  return (
    <section className="panel theme-doc-pane" aria-label={document.title}>
      <div className="row doc-pane-head">
        <ThemeLocalIcon />
        <h2 className="doc-pane-title">{document.title}</h2>
        <StateBadges state={document.state} />
        <div className="row doc-pane-actions">
          {editing ? (
            <>
              <button type="button" className="btn" onClick={stopEditing}>
                {t('cancelEdit')}
              </button>
              <BusyButton
                type="button"
                className="btn btn-primary"
                busy={save.isPending}
                busyText={t('documentationSaving')}
                onClick={() => save.mutate()}
              >
                {t('save')}
              </BusyButton>
            </>
          ) : (
            <>
              {editable && detail.isSuccess ? (
                <button type="button" className="btn btn-primary" onClick={() => setEditing(true)}>
                  {t('documentationEdit')}
                </button>
              ) : null}
              {editable ? (
                <button type="button" className="btn" onClick={onRemove}>
                  {t('themeRemove')}
                </button>
              ) : null}
              <button type="button" className="btn" onClick={onClose}>
                {t('themeDocumentClose')}
              </button>
            </>
          )}
        </div>
      </div>
      <p className="muted small doc-pane-meta">
        {t('themeLocalDocument')} · <span className="mono">{document.path}</span>
      </p>
      <ErrorList messages={[detail.error, save.error].flatMap((error) => (error ? errorMessages(t, error) : []))} />
      {detail.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {detail.isSuccess ? (
        editing ? (
          <div className="doc-pane-editor">
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <MarkdownEditor
                initial={text}
                editable
                label={t('documentationEditorLabel', { title: document.title })}
                fill
                onReady={(h) => {
                  handle.current = h
                }}
                onChange={() => setDirty(true)}
              />
            </Suspense>
          </div>
        ) : text.trim() === '' ? (
          <p className="empty-note">{t('documentationEmptyDocument')}</p>
        ) : (
          <div className="doc-pane-reading">
            <MarkdownView markdown={text} label={document.title} />
          </div>
        )
      ) : null}
    </section>
  )
}
