import { useTranslation } from 'react-i18next'

// Lecture facile d'un JSON Schema (ticket 91d29a37) : l'arbre des propriétés, leurs types,
// les obligatoires et les descriptions. Lecture seule ; le texte brut reste à côté.
// Un `$ref` est montré tel quel (pas résolu) : un schéma de message dupliqué dans le
// contrat peut renvoyer ailleurs, on ne va pas le chercher.

// Au-delà, l'arbre s'arrête (schéma récursif ou très profond) : le texte brut reste lisible.
const MAX_DEPTH = 8

type Schema = Record<string, unknown>

function asSchema(value: unknown): Schema | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Schema) : null
}

function typeLabel(schema: Schema): string {
  if (typeof schema.$ref === 'string') return `→ ${schema.$ref}`
  const type = schema.type
  if (Array.isArray(type)) return type.join(' | ')
  if (typeof type === 'string') {
    const items = asSchema(schema.items)
    return type === 'array' && items ? `${typeLabel(items)}[]` : type
  }
  for (const key of ['oneOf', 'anyOf', 'allOf']) if (Array.isArray(schema[key])) return key
  if (Array.isArray(schema.enum)) return 'enum'
  return ''
}

/** Les propriétés d'un schéma objet (celles des éléments pour un tableau d'objets). */
function childrenOf(schema: Schema): { properties: Schema; required: string[] } | null {
  const items = asSchema(schema.items)
  const target = asSchema(schema.properties) ? schema : items && asSchema(items.properties) ? items : null
  if (!target) return null
  const required = Array.isArray(target.required) ? (target.required as unknown[]).map(String) : []
  return { properties: asSchema(target.properties) ?? {}, required }
}

function Properties({ schema, depth }: { schema: Schema; depth: number }) {
  const { t } = useTranslation()
  const found = childrenOf(schema)
  if (!found || depth > MAX_DEPTH) return null
  return (
    <ul className="json-schema-tree">
      {Object.entries(found.properties).map(([name, raw]) => {
        const child = asSchema(raw) ?? {}
        const enumValues = Array.isArray(child.enum) ? (child.enum as unknown[]).map(String).join(', ') : ''
        return (
          <li key={name}>
            <span className="mono">{name}</span>
            {found.required.includes(name) ? (
              <span className="text-danger" title={t('contratSchemaRequired')} aria-label={t('contratSchemaRequired')}>
                {' *'}
              </span>
            ) : null}{' '}
            <span className="muted small mono">{typeLabel(child)}</span>
            {enumValues ? <span className="muted small"> ({enumValues})</span> : null}
            {typeof child.description === 'string' ? <div className="small">{child.description}</div> : null}
            <Properties schema={child} depth={depth + 1} />
          </li>
        )
      })}
    </ul>
  )
}

export function JsonSchemaTree({ document }: { document: unknown }) {
  const { t } = useTranslation()
  const schema = asSchema(document)
  if (!schema) return <p className="muted">{t('contratSchemaNoTree')}</p>
  return (
    <div className="stack stack-tight">
      {typeof schema.title === 'string' ? <p className="panel-label">{schema.title}</p> : null}
      {typeof schema.description === 'string' ? <p className="small">{schema.description}</p> : null}
      <p className="muted small mono">{typeLabel(schema)}</p>
      {childrenOf(schema) ? <Properties schema={schema} depth={0} /> : <p className="muted small">{t('contratSchemaNoProperty')}</p>}
    </div>
  )
}
