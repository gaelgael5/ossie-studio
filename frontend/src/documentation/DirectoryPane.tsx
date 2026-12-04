import { useTranslation } from 'react-i18next'
import type { DocumentationDirectory, DocumentationDocument } from '../apiClient'
import { contratPath } from '../contrats/paths'
import { OriginLink } from '../navigation/origin'
import { themePath } from '../themes/paths'
import { DirectoryTrail } from './DocumentPane'
import { DocumentStateBadges, linkUrl } from './DocumentationTree'
import { EntryIcon, entryKind } from './EntryIcon'
import { DirectoryIcon } from './NatureIcon'
import { type TreeNode, directoryTitle } from './tree'
import { isThemeDirectory, leadsNowhere } from './virtual'

// Un répertoire, à droite de l'arborescence (ticket ecd59686) : ce qu'il contient, en
// liste — sous-répertoires puis documents, chacun avec son pictogramme. Les filtres de
// l'arborescence s'y appliquent aussi. Un répertoire virtuel (ticket cdebc9cc) se lit
// seulement : on n'y crée, ne renomme ni ne supprime rien ; celui d'un contrat mène au
// contrat, celui d'un thème au thème (ticket 5c0bd047) — le retour ramène ici.

/** Ce que dit un répertoire virtuel de lui-même, selon ce qu'il montre. */
const VIRTUAL_NOTES: Record<NonNullable<DocumentationDirectory['virtual']>, string> = {
  contracts: 'documentationVirtualContractsNote',
  contract: 'documentationVirtualContractNote',
  themes: 'documentationVirtualThemesNote',
  theme: 'documentationVirtualThemeNote',
  theme_type: 'documentationVirtualThemeNote',
}

export function DirectoryPane({
  directory,
  directories,
  content,
  filtered,
  editable,
  onOpenDirectory,
  onOpenDocument,
  onRename,
  onDelete,
}: {
  /** Absent : la racine. */
  directory: DocumentationDirectory | null
  directories: DocumentationDirectory[]
  /** Le contenu direct, déjà filtré et trié comme l'arborescence. */
  content: TreeNode[]
  filtered: boolean
  editable: boolean
  onOpenDirectory: (id: string) => void
  onOpenDocument: (document: DocumentationDocument) => void
  onRename: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation()
  const title = directory ? directoryTitle(directory) : t('documentationTitle')
  const virtual = Boolean(directory?.virtual)
  return (
    <section className="doc-pane" aria-label={title}>
      {directory ? <DirectoryTrail directory={directory.parent} directories={directories} onOpen={onOpenDirectory} /> : null}
      <div className="row doc-pane-head">
        <DirectoryIcon virtual={virtual} />
        <h2 className="doc-pane-title">{title}</h2>
        {directory?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
        {directory?.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
        {directory && editable && !virtual ? (
          <div className="row doc-pane-actions">
            <button type="button" className="btn" onClick={onRename}>
              {t('documentationRename')}
            </button>
            <button type="button" className="btn btn-danger" onClick={onDelete}>
              {t('delete')}
            </button>
          </div>
        ) : null}
        {directory?.contract ? (
          <div className="row doc-pane-actions">
            <OriginLink className="btn" to={contratPath(directory.contract)}>
              {t('documentationOpenContract')}
            </OriginLink>
          </div>
        ) : null}
        {directory?.theme ? (
          <div className="row doc-pane-actions">
            <OriginLink className="btn" to={themePath(directory.theme)}>
              {t('documentationOpenTheme')}
            </OriginLink>
          </div>
        ) : null}
      </div>
      {directory && !virtual ? (
        <p className="muted small doc-pane-meta">
          {t('documentationDirectory')} · <span className="mono">{`documentation/${directory.id}`}</span>
        </p>
      ) : null}
      {directory?.virtual ? <p className="info-note">{t(VIRTUAL_NOTES[directory.virtual])}</p> : null}
      {content.length === 0 ? (
        <p className="empty-note">{t(filtered ? 'documentationDirectoryNoMatch' : 'documentationDirectoryEmpty')}</p>
      ) : (
        <div className="table-wrap">
          <table className="table doc-list" aria-label={t('documentationContent', { title })}>
            <thead>
              <tr>
                <th>{t('documentationFieldTitle')}</th>
                <th>{t('documentationColumnNature')}</th>
              </tr>
            </thead>
            <tbody>
              {content.map((node) =>
                node.kind === 'directory' ? (
                  <tr
                    key={`dir:${node.id}`}
                    className="row-clickable"
                    tabIndex={0}
                    onClick={() => onOpenDirectory(node.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && e.target === e.currentTarget) onOpenDirectory(node.id)
                    }}
                  >
                    <td>
                      <span className="row doc-list-name">
                        <DirectoryIcon virtual={Boolean(node.directory?.virtual)} />
                        <span className="link-strong">{node.title}</span>
                      </span>
                    </td>
                    <td className="muted">
                      {t(node.directory?.virtual ? 'documentationVirtualDirectory' : 'documentationDirectory')} ·{' '}
                      {/* Un thème rassemble des éléments de tous types, pas seulement des documents. */}
                      {t(isThemeDirectory(node.directory) ? 'themeCount' : 'documentationCountDocuments', { count: node.count })}
                    </td>
                  </tr>
                ) : (
                  <DocumentRow key={`doc:${node.id}`} document={node.document} onOpen={() => onOpenDocument(node.document)} />
                ),
              )}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function DocumentRow({ document, onOpen }: { document: DocumentationDocument; onOpen: () => void }) {
  const { t } = useTranslation()
  const url = linkUrl(document)
  return (
    <tr
      className="row-clickable"
      tabIndex={0}
      onClick={(e) => {
        // Un lien externe : le clic sur son titre ouvre le site (nouvel onglet) et le choisit.
        if (!(e.target as HTMLElement).closest('a') && url) window.open(url, '_blank', 'noopener,noreferrer')
        onOpen()
      }}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' || e.target !== e.currentTarget) return
        if (url) window.open(url, '_blank', 'noopener,noreferrer')
        onOpen()
      }}
    >
      <td>
        <span className="row doc-list-name">
          <EntryIcon document={document} />
          {url ? (
            <a className="link-strong" href={url} target="_blank" rel="noopener noreferrer">
              {document.title}
            </a>
          ) : (
            <span className={leadsNowhere(document) ? 'mono doc-tree-unlinked' : 'link-strong'}>{document.title}</span>
          )}
          <DocumentStateBadges document={document} />
        </span>
      </td>
      {/* Une référence cassée ou non visible : son badge l'a déjà dit. */}
      <td className="muted">{leadsNowhere(document) ? '' : entryKind(t, document)}</td>
    </tr>
  )
}
