import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, sessionCapabilities } from '../apiClient'
import type { DocumentationDirectory, DocumentationDocument, ThemeElement, ThemeLocalDocument } from '../apiClient'
import { DiagramReader, isDiagramType } from '../cartographie/DiagramReader'
import { ErrorList } from '../components/ErrorList'
import { IconLink } from '../components/IconButton'
import { MarkdownView } from '../components/MarkdownView'
import { errorMessages } from '../errors'
import { useSession } from '../hooks'
import { OriginLink, useHere, withOrigin } from '../navigation/origin'
import { shapeOf } from '../themes/ElementIcon'
import { THEMES_QUERY, themeDocumentPath, themeElementPath, themePath } from '../themes/paths'
import { DirectoryTrail } from './DocumentPane'
import { DocumentStateBadges } from './DocumentationTree'
import { EntryIcon, entryKind } from './EntryIcon'

// Une ligne d'un répertoire thématique, à droite de l'arborescence (ticket 5c0bd047).
// Gael : « Voir aussi les objets de carto, modèles… : oui, mais attention il faut que
// l'expérience utilisateur (la flèche de retour en haut à gauche) nous ramène au bon
// endroit. »
//
// Un élément qui n'est pas un document de la Documentation ne s'affiche pas ici : il
// s'ouvre dans son propre écran. Le lien retient d'où l'on part (`OriginLink`, ticket
// 0a5b6031) — l'adresse de la Documentation, avec la ligne choisie, les filtres et le
// dépliage : le retour de l'écran ouvert y ramène, vue retrouvée. Un document local au
// thème, qui n'a pas d'autre écran que celui du thème, se lit ici. Une référence cassée
// ou non visible le dit, sans lien vers l'élément.
// (Un document de la Documentation référencé s'ouvre, lui, avec `DocumentPane`.)
//
// Un diagramme (modèle, processus, décision, séquence) se montre ici, en lecture seule
// (ticket 47ee3580). Gael : « Si on à les droits on a un bouton d'édition (le crayon), si
// on clique dessus on bascule dans le vue d'édition. » Le crayon remplace « Ouvrir le
// modèle » : une seule façon d'aller à l'édition ; sans le droit, le lien « Ouvrir » reste,
// vers l'écran du diagramme en lecture.

interface PaneProps {
  /** Une ligne de thème : `theme` est renseigné. */
  document: DocumentationDocument
  directories: DocumentationDirectory[]
  onOpenDirectory: (id: string) => void
}

interface ThemeName {
  slug: string
  label: string
}

export function ThemeEntryPane({ spaceId, branchId, ...pane }: PaneProps & { spaceId: string; branchId: string }) {
  const entry = pane.document.theme
  if (!entry) return null
  return entry.kind === 'local' ? (
    <LocalDocumentPane spaceId={spaceId} branchId={branchId} theme={entry} local={entry.document} {...pane} />
  ) : (
    <ElementPane spaceId={spaceId} branchId={branchId} theme={entry} element={entry.element} {...pane} />
  )
}

/** Ce que ces panneaux ont en commun : l'emplacement, le pictogramme, le titre, l'état, les
 *  actions, et une ligne qui dit ce qu'est l'élément. */
function PaneFrame({
  document,
  directories,
  onOpenDirectory,
  actions,
  meta,
  children,
}: PaneProps & { actions: ReactNode; meta: ReactNode; children: ReactNode }) {
  return (
    <section className="doc-pane" aria-label={document.title}>
      <DirectoryTrail directory={document.directory} directories={directories} onOpen={onOpenDirectory} />
      <div className="row doc-pane-head">
        <EntryIcon document={document} />
        <h2 className="doc-pane-title">{document.title}</h2>
        <DocumentStateBadges document={document} />
        <div className="row doc-pane-actions">{actions}</div>
      </div>
      <p className="muted small doc-pane-meta">{meta}</p>
      {children}
    </section>
  )
}

/** Le libellé du lien vers l'écran d'un élément : « Ouvrir l'objet », « Ouvrir le modèle »… */
function openLabelKey(element: ThemeElement): string {
  return `documentationThemeOpen.${element.type === 'documentation' ? 'documentation' : shapeOf(element)}`
}

/** Un objet, un modèle, une séquence, un processus, une décision — ou une référence qui ne
 *  mène nulle part (cassée, ou vers un élément qu'on n'a pas le droit de lire). */
function ElementPane({
  spaceId,
  branchId,
  theme,
  element,
  ...pane
}: PaneProps & { spaceId: string; branchId: string; theme: ThemeName; element: ThemeElement }) {
  const { t } = useTranslation()
  const here = useHere()
  // Le même droit que les écrans d'édition des diagrammes (Carto*Page).
  const canWrite = sessionCapabilities(useSession().data).includes('cartographie:write')
  const found = element.exists === true
  // L'écran propre de l'élément : seulement s'il existe et se lit.
  const screen = found ? themeElementPath(element) : null
  // Un diagramme cassé ou caché garde l'affichage des références (aucune lecture).
  const diagram = screen && isDiagramType(element.type) ? element.type : null
  return (
    <PaneFrame
      {...pane}
      actions={
        <>
          {screen && !(diagram && canWrite) ? (
            <OriginLink className={diagram ? 'btn' : 'btn btn-primary'} to={screen}>
              {t(openLabelKey(element))}
            </OriginLink>
          ) : null}
          <OriginLink className="btn" to={themePath(theme.slug)}>
            {t('documentationOpenTheme')}
          </OriginLink>
          {/* Le crayon retient d'où l'on part : le retour de l'écran d'édition ramène ici. */}
          {screen && diagram && canWrite ? (
            <IconLink icon="edit" label={t('documentationEditDiagram')} to={withOrigin(screen, here)} />
          ) : null}
        </>
      }
      meta={
        <>
          {/* Trouvé : ce qu'il est. Sinon : la référence telle que le thème l'écrit. */}
          {found ? `${[entryKind(t, pane.document), element.object_type_title].filter(Boolean).join(' · ')} · ` : null}
          <span className="mono">{found ? element.id : `${element.type} · ${element.id}`}</span> ·{' '}
          {t('documentationThemeMeta', { theme: theme.label })}
        </>
      }
    >
      {diagram ? (
        <div className="doc-pane-diagram">
          <DiagramReader spaceId={spaceId} branchId={branchId} type={diagram} id={element.id} />
        </div>
      ) : (
        <p className="info-note">
          {t(found ? 'documentationThemeElementNote' : element.exists === false ? 'themeBrokenHint' : 'themeHiddenHint')}
        </p>
      )}
    </PaneFrame>
  )
}

/** Un document local au thème, en lecture : il vit dans le répertoire du thème, et se
 *  retire depuis le thème. */
function LocalDocumentPane({
  spaceId,
  branchId,
  theme,
  local,
  ...pane
}: PaneProps & { spaceId: string; branchId: string; theme: ThemeName; local: ThemeLocalDocument }) {
  const { t } = useTranslation()
  // La même lecture que l'écran du thème : une seule entrée dans le cache.
  const detail = useQuery({
    queryKey: [THEMES_QUERY, 'document', spaceId, branchId, theme.slug, local.slug],
    queryFn: () => api.getThemeLocalDocument(spaceId, branchId, theme.slug, local.slug),
  })
  const text = detail.data?.text ?? ''
  return (
    <PaneFrame
      {...pane}
      actions={
        <OriginLink className="btn" to={themeDocumentPath(theme.slug, local.slug)}>
          {t('documentationOpenTheme')}
        </OriginLink>
      }
      meta={
        <>
          {t('themeLocalDocument')} · <span className="mono">{local.path}</span> · {t('documentationThemeMeta', { theme: theme.label })}
        </>
      }
    >
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {detail.isSuccess ? (
        text.trim() === '' ? (
          <p className="empty-note">{t('documentationEmptyDocument')}</p>
        ) : (
          <div className="doc-pane-reading">
            <MarkdownView markdown={text} label={pane.document.title} />
          </div>
        )
      ) : null}
    </PaneFrame>
  )
}
