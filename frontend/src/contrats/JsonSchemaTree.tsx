import { Fragment, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Icon } from '../components/IconButton'
import { positiveWords, parseBooleanQuery } from '../search/booleanQuery'
import { ancestorIds, asSchema, buildSchemaTree, filterSchemaTree, highlightParts, type SchemaNode, typeLabel, walk } from './jsonSchemaModel'

// Lecture facile d'un JSON Schema (ticket 91d29a37) : à gauche l'arborescence de l'objet,
// à droite ce qu'on sait de la propriété choisie (Gael, 10/12/2026). Lecture seule ; le
// texte brut reste dans l'onglet voisin. Le modèle (renvois `$ref`, `allOf`, variantes)
// est dans `jsonSchemaModel.ts`.

/** Contraintes affichées dans le détail, dans cet ordre. */
const CONSTRAINTS = [
  'minLength',
  'maxLength',
  'pattern',
  'minimum',
  'maximum',
  'exclusiveMinimum',
  'exclusiveMaximum',
  'multipleOf',
  'minItems',
  'maxItems',
  'uniqueItems',
  'minProperties',
  'maxProperties',
] as const

function shown(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value)
}

function Highlighted({ text, words }: { text: string; words: string[] }) {
  return (
    <>
      {highlightParts(text, words).map((part, i) =>
        part.hit ? (
          <mark key={i} className="jst-mark">
            {part.text}
          </mark>
        ) : (
          part.text
        ),
      )}
    </>
  )
}

function nodeLabel(node: SchemaNode, t: (key: string, options?: Record<string, unknown>) => string): string {
  return node.variant ? t('contratSchemaVariant', { kind: node.variant.kind, index: node.variant.index + 1 }) : node.name
}

export function JsonSchemaTree({ document }: { document: unknown }) {
  const { t } = useTranslation()
  const tree = useMemo(() => buildSchemaTree(document, t('contratSchemaRootName')), [document, t])
  if (!tree) return <p className="muted">{t('contratSchemaNoTree')}</p>
  return <SchemaExplorer tree={tree} />
}

function SchemaExplorer({ tree }: { tree: SchemaNode }) {
  const { t } = useTranslation()
  const all = useMemo(() => walk(tree), [tree])
  const byId = useMemo(() => new Map(all.map((n) => [n.id, n])), [all])
  // Racine ouverte : ses propriétés sont visibles d'emblée, le reste se déplie à la demande.
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(['']))
  const [selected, setSelected] = useState('')
  const items = useRef(new Map<string, HTMLLIElement>())
  const [search, setSearch] = useState('')
  const current = byId.get(selected) ?? tree
  const filter = useMemo(() => filterSchemaTree(tree, search), [tree, search])
  const words = useMemo(() => positiveWords(parseBooleanQuery(search)), [search])

  // Pendant une recherche, l'arbre se réduit aux correspondances et à leurs ancêtres, tous
  // ouverts : les branches sans rien dedans sont masquées plutôt que repliées, car un
  // nœud replié « au cas où » oblige à le déplier pour constater qu'il est vide, et sur un
  // gros schéma c'est tout l'intérêt de chercher qui serait perdu. Vider le champ rend
  // l'arbre tel que l'utilisateur l'avait déplié.
  const childrenOf = (node: SchemaNode) => (filter ? node.children.filter((c) => filter.keep.has(c.id)) : node.children)
  const isOpen = (node: SchemaNode) => (filter ? childrenOf(node).length > 0 : expanded.has(node.id))

  const visible: SchemaNode[] = []
  const collect = (node: SchemaNode) => {
    visible.push(node)
    if (isOpen(node)) childrenOf(node).forEach(collect)
  }
  collect(tree)
  // Le nœud choisi peut avoir été masqué par la recherche : le premier visible reprend le focus clavier.
  const tabbable = visible.some((n) => n.id === current.id) ? current.id : tree.id

  const choose = (id: string, focus = false) => {
    setSelected(id)
    // Choisi depuis le détail (sous-propriété) : ses ancêtres s'ouvrent pour qu'on le voie.
    setExpanded((prev) => new Set([...prev, ...ancestorIds(id)]))
    if (focus) requestAnimationFrame(() => items.current.get(id)?.focus())
  }
  const toggle = (id: string, open?: boolean) =>
    filter
      ? undefined
      : setExpanded((prev) => {
      const next = new Set(prev)
      if (open ?? !next.has(id)) next.add(id)
      else next.delete(id)
      return next
    })

  const onKey = (event: KeyboardEvent<HTMLUListElement>) => {
    const index = visible.findIndex((n) => n.id === current.id)
    const node = visible[index]
    if (!node) return
    const handled = () => event.preventDefault()
    if (event.key === 'ArrowDown' && index < visible.length - 1) {
      handled()
      choose(visible[index + 1].id, true)
    } else if (event.key === 'ArrowUp' && index > 0) {
      handled()
      choose(visible[index - 1].id, true)
    } else if (event.key === 'Home') {
      handled()
      choose(visible[0].id, true)
    } else if (event.key === 'End') {
      handled()
      choose(visible[visible.length - 1].id, true)
    } else if (event.key === 'ArrowRight' && childrenOf(node).length > 0) {
      handled()
      if (!isOpen(node)) toggle(node.id, true)
      else choose(childrenOf(node)[0].id, true)
    } else if (event.key === 'ArrowLeft') {
      handled()
      if (isOpen(node) && childrenOf(node).length > 0) toggle(node.id, false)
      else if (node.id !== '') choose(ancestorIds(node.id).pop() ?? '', true)
    }
  }

  const row = (node: SchemaNode, level: number) => {
    const open = isOpen(node)
    const expandable = childrenOf(node).length > 0
    const active = node.id === current.id
    const hit = filter?.matches.has(node.id) ?? false
    const type = typeLabel(node)
    return (
      <li
        key={node.id}
        role="treeitem"
        aria-level={level}
        aria-expanded={expandable ? open : undefined}
        aria-selected={active}
        tabIndex={node.id === tabbable ? 0 : -1}
        ref={(el) => {
          if (el) items.current.set(node.id, el)
          else items.current.delete(node.id)
        }}
        className="carto-tree-item"
      >
        <div
          className={`row carto-tree-row jst-row${active ? ' active' : ''}${hit ? ' jst-hit' : ''}`}
          style={{ paddingLeft: `${(level - 1) * 18}px` }}
          onClick={() => choose(node.id)}
        >
          {expandable ? (
            <span
              className="carto-tree-toggle"
              aria-hidden="true"
              onClick={(e) => {
                e.stopPropagation()
                toggle(node.id)
              }}
            >
              <Icon name={open ? 'down' : 'right'} />
            </span>
          ) : (
            <span className="carto-tree-toggle carto-tree-leaf" aria-hidden="true" />
          )}
          <span className={`jst-name${node.variant ? '' : ' mono'}`}>{hit ? <Highlighted text={nodeLabel(node, t)} words={words} /> : nodeLabel(node, t)}</span>
          {node.required ? (
            <span className="text-danger" title={t('contratSchemaRequired')} aria-label={t('contratSchemaRequired')}>
              *
            </span>
          ) : null}
          {type ? <span className="jst-type mono">{hit ? <Highlighted text={type} words={words} /> : type}</span> : null}
        </div>
        {expandable && open ? (
          <ul role="group" className="carto-tree-group">
            {childrenOf(node).map((child) => row(child, level + 1))}
          </ul>
        ) : null}
      </li>
    )
  }

  const expandable = all.filter((n) => n.children.length > 0).map((n) => n.id)
  return (
    <div className="jst">
      <div className="jst-tree">
        <div className="jst-search">
          <input
            type="search"
            className="input"
            aria-label={t('contratSchemaSearch')}
            title={t('searchSyntaxHint')}
            placeholder={t('contratSchemaSearch')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {filter ? (
            <p className="muted small" role="status">
              {filter.matches.size > 0 ? t('contratSchemaSearchCount', { count: filter.matches.size }) : t('contratSchemaSearchNone')}
            </p>
          ) : null}
        </div>
        <div className="row jst-tree-actions">
          <button type="button" className="btn btn-sm" disabled={filter !== null} onClick={() => setExpanded(new Set(expandable))}>
            {t('cartoTreeExpandAll')}
          </button>
          <button type="button" className="btn btn-sm" disabled={filter !== null} onClick={() => setExpanded(new Set(['']))}>
            {t('cartoTreeCollapseAll')}
          </button>
        </div>
        <ul role="tree" className="carto-tree" aria-label={t('contratSchemaTreeLabel')} onKeyDown={onKey}>
          {row(tree, 1)}
        </ul>
      </div>
      <SchemaDetail node={current} onChoose={(id) => choose(id, true)} />
    </div>
  )
}

function SchemaDetail({ node, onChoose }: { node: SchemaNode; onChoose: (id: string) => void }) {
  const { t } = useTranslation()
  const schema = node.schema
  const type = typeLabel(node)
  const enumValues = Array.isArray(schema.enum) ? (schema.enum as unknown[]) : null
  const examples = Array.isArray(schema.examples) ? (schema.examples as unknown[]) : 'example' in schema ? [schema.example] : []
  const constraints = CONSTRAINTS.filter((key) => key in schema)
  const flags = [
    schema.nullable === true || (Array.isArray(schema.type) && schema.type.includes('null')) ? t('contratSchemaNullable') : null,
    schema.readOnly === true ? t('contratSchemaReadOnly') : null,
    schema.writeOnly === true ? t('contratSchemaWriteOnly') : null,
    schema.deprecated === true ? t('contratSchemaDeprecated') : null,
  ].filter((f): f is string => f !== null)
  const additional = asSchema(schema.additionalProperties)
  return (
    <aside className="jst-detail" aria-label={t('contratSchemaDetailLabel')}>
      {node.trail.length > 1 ? <p className="muted small jst-trail">{node.trail.join(' › ')}</p> : null}
      <h3 className={node.variant ? '' : 'mono'}>{nodeLabel(node, t)}</h3>
      {typeof schema.title === 'string' && schema.title !== node.name ? <p className="jst-title">{schema.title}</p> : null}
      {typeof schema.description === 'string' ? <p className="jst-description">{schema.description}</p> : null}
      <dl className="jst-facts">
        {type ? (
          <>
            <dt>{t('contratSchemaType')}</dt>
            <dd className="mono">{type}</dd>
          </>
        ) : null}
        {node.id !== '' && !node.variant ? (
          <>
            <dt>{t('contratSchemaRequiredLabel')}</dt>
            <dd>{node.required ? t('yes') : t('no')}</dd>
          </>
        ) : null}
        {typeof schema.format === 'string' ? (
          <>
            <dt>{t('contratSchemaFormatKeyword')}</dt>
            <dd className="mono">{schema.format}</dd>
          </>
        ) : null}
        {enumValues ? (
          <>
            <dt>{t('contratSchemaEnum')}</dt>
            <dd>
              <ul className="jst-values">
                {enumValues.map((v, i) => (
                  <li key={i} className="mono">
                    {shown(v)}
                  </li>
                ))}
              </ul>
            </dd>
          </>
        ) : null}
        {'const' in schema ? (
          <>
            <dt>{t('contratSchemaConst')}</dt>
            <dd className="mono">{shown(schema.const)}</dd>
          </>
        ) : null}
        {'default' in schema ? (
          <>
            <dt>{t('contratSchemaDefault')}</dt>
            <dd className="mono">{shown(schema.default)}</dd>
          </>
        ) : null}
        {examples.length > 0 ? (
          <>
            <dt>{t('contratSchemaExamples')}</dt>
            <dd>
              <ul className="jst-values">
                {examples.map((v, i) => (
                  <li key={i} className="mono">
                    {shown(v)}
                  </li>
                ))}
              </ul>
            </dd>
          </>
        ) : null}
        {constraints.map((key) => (
          <Fragment key={key}>
            <dt>{t(`contratSchemaConstraint.${key}`)}</dt>
            <dd className="mono">{shown(schema[key])}</dd>
          </Fragment>
        ))}
        {additional ? (
          <>
            <dt>{t('contratSchemaAdditional')}</dt>
            <dd className="mono">{typeLabel({ schema: additional, ref: typeof additional.$ref === 'string' ? additional.$ref : null }) || '—'}</dd>
          </>
        ) : null}
        {flags.length > 0 ? (
          <>
            <dt>{t('contratSchemaFlags')}</dt>
            <dd>{flags.join(' · ')}</dd>
          </>
        ) : null}
        {node.ref ? (
          <>
            <dt>{t('contratSchemaRef')}</dt>
            <dd>
              <span className="mono">{node.ref}</span>
              {node.refUnresolved ? <span className="muted small"> — {t('contratSchemaRefUnresolved')}</span> : null}
              {node.cycle ? <span className="muted small"> — {t('contratSchemaRefCycle')}</span> : null}
            </dd>
          </>
        ) : null}
      </dl>
      {node.truncated ? <p className="muted small">{t('contratSchemaTruncated')}</p> : null}
      {node.children.length > 0 ? (
        <div className="stack stack-tight">
          <p className="panel-label">{t('contratSchemaChildren', { count: node.children.length })}</p>
          <ul className="jst-children">
            {node.children.map((child) => (
              <li key={child.id}>
                <button type="button" className="btn-link" onClick={() => onChoose(child.id)}>
                  <span className={child.variant ? '' : 'mono'}>{nodeLabel(child, t)}</span>
                </button>
                {child.required ? <span className="text-danger" aria-label={t('contratSchemaRequired')}> *</span> : null}
                <span className="muted small mono"> {typeLabel(child)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : node.id === '' ? (
        <p className="muted small">{t('contratSchemaNoProperty')}</p>
      ) : null}
    </aside>
  )
}
