import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoObjectDetail, CartoObjectPresentation, CartoTreeNode, CartoTreeTag } from '../apiClient'
import { Icon } from '../components/IconButton'
import { RelatedDoc } from './RelationChevrons'
import type { RelatedItem } from './RelationChevrons'

// Les objets reliés en arbre dans la fiche d'un objet (ticket 1b8195c5, epic « Mise en
// forme des relations - Arbre ») : depuis l'objet, la même relation suivie de niveau en
// niveau ; le serveur construit l'arbre (profondeur réglée, ordre et filtre à chaque
// niveau, objets déjà présents plus haut marqués, troncature). À l'ouverture, le premier
// niveau est visible et replié ; « Tout déplier », « Tout replier ». Un clic sur un nœud
// montre sa documentation sous le bloc, comme un chevron. Accessible au clavier : flèches
// haut et bas pour se déplacer, droite pour déplier, gauche pour replier, Entrée pour le
// détail.
//
// Étiquettes (ticket 1fb8fac3) : sur chaque nœud, à droite, les objets reliés par une
// deuxième puis une troisième relation réglée (les applications qui supportent une
// sous-capacité), par nom ; les deux familles se distinguent par leur style et par le
// titre de leur relation (infobulle, nom accessible). Au-delà de 4, « +N » déplie le
// reste. Un clic sur une étiquette montre sa documentation, comme un nœud.

/** Le chemin d'un nœud dans l'arbre : un même objet peut y paraître deux fois. */
const ROOT = 'r'
/** Étiquettes montrées d'une relation sur un nœud avant « +N ». */
const TAGS_SHOWN = 4

type Flat = { path: string; parent: string | null; level: number; node: CartoTreeNode | null }

function pathsWithChildren(nodes: CartoTreeNode[], prefix: string, out: string[]): string[] {
  nodes.forEach((n, i) => {
    const path = `${prefix}.${i}`
    if (n.enfants.length > 0) {
      out.push(path)
      pathsWithChildren(n.enfants, path, out)
    }
  })
  return out
}

/** Les nœuds visibles, dans l'ordre de l'écran (racine comprise), pour le clavier. */
function visible(nodes: CartoTreeNode[], expanded: Set<string>): Flat[] {
  const out: Flat[] = [{ path: ROOT, parent: null, level: 1, node: null }]
  const walk = (list: CartoTreeNode[], parent: string, level: number) => {
    list.forEach((n, i) => {
      const path = `${parent}.${i}`
      out.push({ path, parent, level, node: n })
      if (expanded.has(path)) walk(n.enfants, path, level + 1)
    })
  }
  if (expanded.has(ROOT)) walk(nodes, ROOT, 2)
  return out
}

export function RelationTree({ detail, presentation }: { detail: CartoObjectDetail; presentation: CartoObjectPresentation }) {
  const { t } = useTranslation()
  const nodes = presentation.arbre?.noeuds ?? []
  const title = presentation.titre?.trim() || presentation.relation_title
  // À l'ouverture : la racine dépliée, le premier niveau visible et replié.
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set([ROOT]))
  const [focused, setFocused] = useState<string>(ROOT)
  // L'élément dont le détail est montré : un nœud (son chemin) ou une étiquette.
  const [picked, setPicked] = useState<{ id: string; item: RelatedItem } | null>(null)
  const [openTags, setOpenTags] = useState<Set<string>>(() => new Set())
  const items = useRef(new Map<string, HTMLLIElement>())
  const flat = visible(nodes, expanded)
  const byPath = new Map(flat.map((f) => [f.path, f]))
  const root: RelatedItem = { name: detail.name, key: detail.key, ref: detail.ref, exists: true, documentation: detail.documentation }
  const itemOf = (path: string): RelatedItem | null => {
    if (path === ROOT) return root
    const node = byPath.get(path)?.node
    return node ? { name: node.name, key: node.key, ref: node.ref, exists: true, documentation: node.documentation } : null
  }
  const chosen = picked?.item ?? null
  const pick = (id: string, item: RelatedItem | null) =>
    setPicked((current) => (current?.id === id || !item ? null : { id, item }))
  const tagItem = (tag: CartoTreeTag): RelatedItem => ({ name: tag.name, key: tag.key, ref: tag.ref, exists: true, documentation: tag.documentation })
  const labelTitles = presentation.tree_label_titles ?? []
  const tags = (path: string, node: CartoTreeNode) => {
    const groups = node.etiquettes ?? []
    if (!groups.some((g) => g.length > 0)) return null
    return (
      <span className="row carto-tree-tags">
        {groups.map((group, g) => {
          const relation = labelTitles[g] ?? ''
          const key = `${path}:${g}`
          const all = openTags.has(key)
          const shown = all ? group : group.slice(0, TAGS_SHOWN)
          const more = group.length - shown.length
          return (
            <span key={g} className={`row carto-tree-tag-group carto-tree-tag-${g + 1}`}>
              {shown.map((tag) => {
                const id = `tag:${key}:${tag.ref}`
                return (
                  <button
                    key={tag.ref}
                    type="button"
                    className={`carto-tree-tag${picked?.id === id ? ' active' : ''}`}
                    title={relation}
                    aria-label={t('cartoTreeTag', { relation, name: tag.name })}
                    aria-pressed={picked?.id === id}
                    onClick={(e) => {
                      e.stopPropagation()
                      pick(id, tagItem(tag))
                    }}
                  >
                    {tag.name}
                  </button>
                )
              })}
              {more > 0 ? (
                <button
                  type="button"
                  className="carto-tree-tag carto-tree-tag-more"
                  aria-label={t('cartoTreeTagsMoreOf', { count: more, relation })}
                  onClick={(e) => {
                    e.stopPropagation()
                    setOpenTags((current) => new Set(current).add(key))
                  }}
                >
                  {t('cartoTreeTagsMore', { count: more })}
                </button>
              ) : null}
            </span>
          )
        })}
      </span>
    )
  }
  const hasChildren = (path: string) => (path === ROOT ? nodes.length > 0 : (byPath.get(path)?.node?.enfants.length ?? 0) > 0)
  const toggle = (path: string, open?: boolean) =>
    setExpanded((current) => {
      const next = new Set(current)
      const shouldOpen = open ?? !next.has(path)
      if (shouldOpen) next.add(path)
      else next.delete(path)
      return next
    })
  const focus = (path: string) => {
    setFocused(path)
    items.current.get(path)?.focus()
  }
  const onKey = (event: KeyboardEvent<HTMLUListElement>) => {
    const index = flat.findIndex((f) => f.path === focused)
    const current = flat[index]
    if (!current) return
    const handled = () => {
      event.preventDefault()
      event.stopPropagation()
    }
    if (event.key === 'ArrowDown' && index < flat.length - 1) {
      handled()
      focus(flat[index + 1].path)
    } else if (event.key === 'ArrowUp' && index > 0) {
      handled()
      focus(flat[index - 1].path)
    } else if (event.key === 'ArrowRight' && hasChildren(current.path)) {
      handled()
      if (!expanded.has(current.path)) toggle(current.path, true)
      else focus(`${current.path}.0`)
    } else if (event.key === 'ArrowLeft') {
      handled()
      if (expanded.has(current.path) && hasChildren(current.path)) toggle(current.path, false)
      else if (current.parent) focus(current.parent)
    } else if (event.key === 'Enter' || event.key === ' ') {
      handled()
      pick(current.path, itemOf(current.path))
    }
  }
  const row = (path: string, label: string, node: CartoTreeNode | null, level: number, children: CartoTreeNode[]) => {
    const open = expanded.has(path)
    const expandable = children.length > 0 && !node?.deja_present
    const active = picked?.id === path
    return (
      <li
        key={path}
        role="treeitem"
        aria-level={level}
        aria-expanded={expandable ? open : undefined}
        aria-selected={active}
        tabIndex={focused === path ? 0 : -1}
        ref={(el) => {
          if (el) items.current.set(path, el)
          else items.current.delete(path)
        }}
        onFocus={(e) => {
          if (e.target === e.currentTarget) setFocused(path)
        }}
        className={`carto-tree-item${node?.deja_present ? ' carto-tree-repeat' : ''}`}
      >
        <div className={`row carto-tree-row${active ? ' active' : ''}`} style={{ paddingLeft: `${(level - 1) * 20}px` }}>
          {expandable ? (
            <span
              className="carto-tree-toggle"
              aria-hidden="true"
              onClick={(e) => {
                e.stopPropagation()
                toggle(path)
              }}
            >
              <Icon name={open ? 'down' : 'right'} />
            </span>
          ) : (
            <span className="carto-tree-toggle carto-tree-leaf" aria-hidden="true" />
          )}
          <span
            className="carto-tree-label"
            onClick={() => {
              setFocused(path)
              pick(path, itemOf(path))
            }}
          >
            {label}
          </span>
          {expandable && !open ? <span className="muted small">{t('cartoTreeCount', { count: children.length })}</span> : null}
          {node?.deja_present ? <span className="muted small">{t('cartoTreeAlready')}</span> : null}
          {node ? tags(path, node) : null}
        </div>
        {expandable && open ? (
          <ul role="group" className="carto-tree-group">
            {children.map((child, i) => row(`${path}.${i}`, child.name, child, level + 1, child.enfants))}
          </ul>
        ) : null}
      </li>
    )
  }
  return (
    <section className="panel carto-section carto-tree-band" aria-label={title}>
      <div className="row carto-section-head">
        <h2 className="carto-detail-title">
          {title} · {nodes.length}
        </h2>
        {nodes.length > 0 ? (
          <div className="row carto-tree-actions">
            <button type="button" className="btn btn-sm" onClick={() => setExpanded(new Set([ROOT, ...pathsWithChildren(nodes, ROOT, [])]))}>
              {t('cartoTreeExpandAll')}
            </button>
            <button type="button" className="btn btn-sm" onClick={() => setExpanded(new Set([ROOT]))}>
              {t('cartoTreeCollapseAll')}
            </button>
          </div>
        ) : null}
      </div>
      {nodes.length === 0 ? (
        <p className="muted">{t('cartoChevronsEmpty')}</p>
      ) : (
        <ul role="tree" className="carto-tree" aria-label={t('cartoTreeList', { relation: presentation.relation_title })} onKeyDown={onKey}>
          {row(ROOT, detail.name || detail.key, null, 1, nodes)}
        </ul>
      )}
      {presentation.arbre?.tronque ? <p className="info-note small">{t('cartoTreeTruncated', { max: 500 })}</p> : null}
      {chosen ? <RelatedDoc item={chosen} /> : null}
    </section>
  )
}
