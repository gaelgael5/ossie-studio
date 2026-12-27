import type { ControlElement, GroupLayout, UISchemaElement, VerticalLayout } from '@jsonforms/core'
import { propertiesOf, type Schema } from './controls'

// La mise en page d'une fiche (l'« UI schema » de JSON Forms) est **générée** : une
// section par catégorie du type (fichier d'extension `cartographie/types/<slug>.extend.yaml`,
// ticket fc3d76ee), « Sans catégorie » en dernier. Elle n'est jamais écrite sur disque :
// le schéma du type reste le seul document qui décrit les propriétés (ticket 83c2cf15).

export interface Categories {
  categories: { slug: string; label: string }[]
  properties: Record<string, string>
}

export interface Section {
  /** Le titre de la section ; null : pas de section (le type n'a pas de catégorie). */
  label: string | null
  names: string[]
}

/** Les sections d'une fiche : `visible` restreint les propriétés montrées (repli des
 *  facultatives vides), dans l'ordre du schéma ; une section vide n'est pas rendue.
 *  Avec `archimate`, les attributs propres au type ArchiMate (`x-archimate` : sens d'un
 *  accès…) ouvrent la fiche dans leur propre section : ils ne se catégorisent pas. */
export function sectionsOf(
  schema: Schema,
  categories: Categories | null | undefined,
  visible: string[] | null,
  uncategorized: string,
  archimate?: string,
): Section[] {
  const props = Object.fromEntries(propertiesOf(schema))
  // `x-masquee` : propriété masquée dans les grilles des objets, réglée dans son type
  // (ticket cfb749d4) ; elle reste dans le schéma, donc validée, et dans l'objet.
  const all = propertiesOf(schema)
    .filter(([, prop]) => !prop?.['x-masquee'])
    .map(([name]) => name)
    .filter((name) => !visible || visible.includes(name))
  const attributes = archimate ? all.filter((name) => Boolean(props[name]?.['x-archimate'])) : []
  const names = all.filter((name) => !attributes.includes(name))
  const head: Section[] = attributes.length > 0 ? [{ label: archimate ?? null, names: attributes }] : []
  if (names.length === 0) return head
  if (!categories || categories.categories.length === 0) {
    // Sans catégorie : une seule liste ; après les attributs ArchiMate, elle se nomme.
    return [...head, { label: head.length > 0 ? uncategorized : null, names }]
  }
  const known = new Set(categories.categories.map((c) => c.slug))
  const sections: Section[] = categories.categories.map((c) => ({
    label: c.label,
    names: names.filter((name) => categories.properties[name] === c.slug),
  }))
  sections.push({ label: uncategorized, names: names.filter((name) => !known.has(categories.properties[name])) })
  return [...head, ...sections].filter((s) => s.names.length > 0)
}

/** Le pointeur JSON d'une propriété de premier niveau (`~` et `/` échappés). */
export function scopeOf(name: string): string {
  return `#/properties/${name.replace(/~/g, '~0').replace(/\//g, '~1')}`
}

function control(name: string, label?: string): ControlElement {
  return { type: 'Control', scope: scopeOf(name), label: label ?? name }
}

/** La mise en page d'une fiche ; `labels` : le nom affiché d'une propriété quand il
 *  diffère de sa clé (réglages de l'Inspecteur d'un type, ticket 053d7451). */
export function sheetUiSchema(sections: Section[], labels?: (name: string) => string): VerticalLayout {
  const controls = (names: string[]) => names.map((name) => control(name, labels?.(name)))
  const elements = sections.flatMap<UISchemaElement>((s) => {
    if (s.label === null) return controls(s.names)
    const group: GroupLayout = { type: 'Group', label: s.label, elements: controls(s.names) }
    return [group]
  })
  return { type: 'VerticalLayout', elements }
}

/** La mise en page sans les propriétés de premier niveau `hidden` (cachées par leur
 *  condition d'affichage, ticket b808461a) ; une section vidée disparaît. */
export function withoutProperties(layout: UISchemaElement, hidden: string[]): UISchemaElement {
  if (hidden.length === 0) return layout
  const scopes = new Set(hidden.map(scopeOf))
  const keep = (elements: UISchemaElement[]): UISchemaElement[] =>
    elements.flatMap((element) => {
      if (element.type === 'Control') return scopes.has((element as ControlElement).scope) ? [] : [element]
      const children = (element as GroupLayout).elements
      if (!Array.isArray(children)) return [element]
      const kept = keep(children)
      return kept.length > 0 ? [{ ...element, elements: kept } as UISchemaElement] : []
    })
  const elements = (layout as VerticalLayout).elements
  return Array.isArray(elements) ? ({ ...layout, elements: keep(elements) } as UISchemaElement) : layout
}

/** Les propriétés de premier niveau rendues par une mise en page, nom → libellé affiché. */
export function controlLabels(layout: UISchemaElement): Map<string, string> {
  const out = new Map<string, string>()
  const visit = (element: UISchemaElement) => {
    if (element.type === 'Control') {
      const { scope, label } = element as ControlElement
      const match = /^#\/properties\/([^/]+)$/.exec(scope)
      if (match) {
        const name = match[1].replace(/~1/g, '/').replace(/~0/g, '~')
        out.set(name, typeof label === 'string' ? label : name)
      }
      return
    }
    const children = (element as GroupLayout).elements
    if (Array.isArray(children)) children.forEach(visit)
  }
  visit(layout)
  return out
}

/** Les propriétés d'un objet imbriqué, sans section, dans l'ordre de son schéma. */
export function objectUiSchema(schema: Schema | undefined): VerticalLayout {
  return { type: 'VerticalLayout', elements: propertiesOf(schema).map(([name]) => control(name)) }
}
