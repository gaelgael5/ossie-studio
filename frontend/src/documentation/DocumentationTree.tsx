import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { DocumentationDocument } from '../apiClient'
import { Icon } from '../components/IconButton'
import { EntryIcon, entryKind } from './EntryIcon'
import { DirectoryIcon } from './NatureIcon'
import { type TreeNode, parentOf, visibleNodes } from './tree'
import { leadsNowhere } from './virtual'

// L'arborescence de l'espace Documentation (ticket ecd59686) : les répertoires et les
// documents, chacun avec son pictogramme. La racine est une ligne comme les autres : la
// choisir montre ce qu'elle contient. Au clavier : flèches haut et bas d'une ligne à
// l'autre, droite et gauche pour déplier et replier, Entrée pour ouvrir.
// Dans un répertoire thématique (ticket 5c0bd047), une ligne montre un élément du thème,
// document ou non : son pictogramme et son nom sont ceux de l'élément (`EntryIcon`).

/** La clé d'une ligne : un document et un répertoire peuvent porter la même identité. */
export function rowKey(kind: 'directory' | 'document', id: string): string {
  return `${kind === 'directory' ? 'dir' : 'doc'}:${id}`
}

const ROOT_KEY = rowKey('directory', '')

/** L'adresse d'un lien externe ouvrable ; vide si le lien se lit mal. */
export function linkUrl(document: DocumentationDocument): string {
  return document.nature === 'link' && /^https?:\/\//i.test(document.url ?? '') ? (document.url ?? '') : ''
}

export function DocumentStateBadges({ document }: { document: DocumentationDocument }) {
  const { t } = useTranslation()
  // Ligne d'un répertoire thématique (ticket 5c0bd047) : une référence qui ne mène nulle
  // part le dit, avec les mots de l'écran du thème.
  const exists = document.theme?.kind === 'element' ? document.theme.element.exists : true
  return (
    <>
      {exists === false ? (
        <span className="badge badge-danger" title={t('themeBrokenHint')}>
          {t('themeBroken')}
        </span>
      ) : null}
      {exists === null ? (
        <span className="badge badge-muted" title={t('themeHiddenHint')}>
          {t('themeHidden')}
        </span>
      ) : null}
      {document.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
      {document.state === 'modified' ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
      {/* Copie de raw (ticket b390e4c0) : l'original a changé, ou n'existe plus. */}
      {document.origin?.state === 'changed' ? (
        <span className="badge badge-warn" title={t('documentationOriginChanged')}>
          {t('documentationOriginChangedBadge')}
        </span>
      ) : null}
      {document.origin?.state === 'missing' ? (
        <span className="badge badge-muted" title={t('documentationOriginMissing', { source: document.origin.source })}>
          {t('documentationOriginMissingBadge')}
        </span>
      ) : null}
      {document.problems.length > 0 ? (
        <span className="badge badge-danger" title={t('documentationProblemsCount', { count: document.problems.length })}>
          {t('documentationProblemsBadge')}
        </span>
      ) : null}
    </>
  )
}

export function DocumentationTree({
  rootTitle,
  nodes,
  selected,
  closed,
  onToggle,
  onOpenDocument,
  onOpenDirectory,
}: {
  rootTitle: string
  nodes: TreeNode[]
  /** La ligne choisie (`rowKey`). */
  selected: string
  closed: ReadonlySet<string>
  onToggle: (directory: string, open: boolean) => void
  onOpenDocument: (document: DocumentationDocument) => void
  onOpenDirectory: (id: string) => void
}) {
  const { t } = useTranslation()
  const items = useRef(new Map<string, HTMLLIElement>())
  const [focused, setFocused] = useState(selected)
  const flat = useMemo(() => visibleNodes(nodes, closed), [nodes, closed])
  const keys = useMemo(() => [ROOT_KEY, ...flat.map((n) => rowKey(n.kind, n.id))], [flat])
  // La ligne qui prend le focus au clavier : celle qu'on a parcourue, sinon la sélection.
  const tabStop = keys.includes(focused) ? focused : keys.includes(selected) ? selected : ROOT_KEY
  // La ligne choisie reste sous les yeux : à l'ouverture d'un lien, et au retour d'un
  // autre écran, on retrouve sa place dans la liste (ticket 0a5b6031).
  useEffect(() => {
    const row = items.current.get(selected)?.querySelector('.doc-tree-row')
    if (row && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest' })
  }, [selected])
  const focus = (key: string) => {
    setFocused(key)
    items.current.get(key)?.focus()
  }
  const open = (node: TreeNode) => {
    if (node.kind === 'directory') {
      onOpenDirectory(node.id)
      return
    }
    // Un lien externe : le site s'ouvre dans un nouvel onglet, et le lien reste choisi ici
    // (son titre, son adresse et ses actions à droite).
    const url = linkUrl(node.document)
    if (url) window.open(url, '_blank', 'noopener,noreferrer')
    onOpenDocument(node.document)
  }
  const onKey = (event: KeyboardEvent<HTMLUListElement>) => {
    const index = keys.indexOf(tabStop)
    const node = index > 0 ? flat[index - 1] : null
    const handled = () => {
      event.preventDefault()
      event.stopPropagation()
    }
    if (event.key === 'ArrowDown' && index < keys.length - 1) {
      handled()
      focus(keys[index + 1])
    } else if (event.key === 'ArrowUp' && index > 0) {
      handled()
      focus(keys[index - 1])
    } else if (event.key === 'ArrowRight' && node?.kind === 'directory' && node.children.length > 0) {
      handled()
      if (closed.has(node.id)) onToggle(node.id, true)
      else focus(keys[index + 1])
    } else if (event.key === 'ArrowLeft' && node) {
      handled()
      if (node.kind === 'directory' && node.children.length > 0 && !closed.has(node.id)) onToggle(node.id, false)
      // Le répertoire d'une ligne : pas d'après son identité, qui peut porter des `/` de plus.
      else focus(rowKey('directory', node.kind === 'document' ? node.document.directory : parentOf(node.id)))
    } else if (event.key === 'Enter' || event.key === ' ') {
      handled()
      if (node) open(node)
      else onOpenDirectory('')
    }
  }
  const register = (key: string) => (el: HTMLLIElement | null) => {
    if (el) items.current.set(key, el)
    else items.current.delete(key)
  }
  const row = (node: TreeNode, level: number) => {
    const key = rowKey(node.kind, node.id)
    const active = selected === key
    const indent = { paddingLeft: `${(level - 1) * 18}px` }
    if (node.kind === 'document') {
      const url = linkUrl(node.document)
      // Une référence de thème qui ne mène nulle part : son identité, sans la couleur d'un lien.
      const labelClass = `doc-tree-label${leadsNowhere(node.document) ? ' doc-tree-unlinked mono' : ''}`
      return (
        <li
          key={key}
          role="treeitem"
          // Le nom de la ligne : son titre et sa nature — pour une ligne de thème, ce
          // qu'est l'élément (sans lui, une ligne porterait aussi le texte de tout ce
          // qu'elle contient).
          aria-label={t('documentationTreeDocument', { title: node.title, nature: entryKind(t, node.document) })}
          aria-level={level}
          aria-selected={active}
          tabIndex={tabStop === key ? 0 : -1}
          ref={register(key)}
          onFocus={(e) => {
            if (e.target === e.currentTarget) setFocused(key)
          }}
          className="carto-tree-item"
        >
          <div className={`row carto-tree-row doc-tree-row${active ? ' active' : ''}`} style={indent}>
            <span className="carto-tree-toggle carto-tree-leaf" aria-hidden="true" />
            <EntryIcon document={node.document} />
            {url ? (
              <a
                className={labelClass}
                href={url}
                target="_blank"
                rel="noopener noreferrer"
                tabIndex={-1}
                onClick={() => {
                  setFocused(key)
                  onOpenDocument(node.document)
                }}
              >
                {node.title}
              </a>
            ) : (
              <span
                className={labelClass}
                onClick={() => {
                  setFocused(key)
                  onOpenDocument(node.document)
                }}
              >
                {node.title}
              </span>
            )}
            <DocumentStateBadges document={node.document} />
          </div>
        </li>
      )
    }
    const expandable = node.children.length > 0
    const isOpen = !closed.has(node.id)
    const virtual = Boolean(node.directory?.virtual)
    return (
      <li
        key={key}
        role="treeitem"
        aria-label={virtual ? t('documentationTreeVirtual', { title: node.title }) : node.title}
        aria-level={level}
        aria-expanded={expandable ? isOpen : undefined}
        aria-selected={active}
        tabIndex={tabStop === key ? 0 : -1}
        ref={register(key)}
        onFocus={(e) => {
          if (e.target === e.currentTarget) setFocused(key)
        }}
        className="carto-tree-item"
      >
        <div className={`row carto-tree-row doc-tree-row${active ? ' active' : ''}`} style={indent}>
          {expandable ? (
            <span
              className="carto-tree-toggle"
              aria-hidden="true"
              onClick={(e) => {
                e.stopPropagation()
                onToggle(node.id, !isOpen)
              }}
            >
              <Icon name={isOpen ? 'down' : 'right'} />
            </span>
          ) : (
            <span className="carto-tree-toggle carto-tree-leaf" aria-hidden="true" />
          )}
          <DirectoryIcon virtual={virtual} />
          <span
            className="doc-tree-label doc-tree-directory"
            onClick={() => {
              setFocused(key)
              onOpenDirectory(node.id)
            }}
          >
            {node.title}
          </span>
          {node.directory?.state === 'created' ? <span className="badge carto-badge-new">{t('cartoNew')}</span> : null}
          {node.count > 0 ? <span className="muted small doc-tree-count">{node.count}</span> : null}
        </div>
        {expandable && isOpen ? (
          <ul role="group" className="carto-tree-group">
            {node.children.map((child) => row(child, level + 1))}
          </ul>
        ) : null}
      </li>
    )
  }
  const rootActive = selected === ROOT_KEY
  return (
    <ul role="tree" className="carto-tree doc-tree" aria-label={t('documentationTree')} onKeyDown={onKey}>
      <li
        role="treeitem"
        aria-label={rootTitle}
        aria-level={1}
        aria-expanded={nodes.length > 0 ? true : undefined}
        aria-selected={rootActive}
        tabIndex={tabStop === ROOT_KEY ? 0 : -1}
        ref={register(ROOT_KEY)}
        onFocus={(e) => {
          if (e.target === e.currentTarget) setFocused(ROOT_KEY)
        }}
        className="carto-tree-item"
      >
        <div className={`row carto-tree-row doc-tree-row${rootActive ? ' active' : ''}`}>
          <DirectoryIcon />
          <span
            className="doc-tree-label doc-tree-directory"
            onClick={() => {
              setFocused(ROOT_KEY)
              onOpenDirectory('')
            }}
          >
            {rootTitle}
          </span>
        </div>
        {nodes.length > 0 ? (
          <ul role="group" className="carto-tree-group">
            {nodes.map((child) => row(child, 2))}
          </ul>
        ) : null}
      </li>
    </ul>
  )
}
