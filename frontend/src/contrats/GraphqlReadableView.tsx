import type { MouseEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { GraphqlArgument, GraphqlField, GraphqlKind, GraphqlRoot, GraphqlTypeText, GraphqlView } from '../apiClient'

// Lecture facile d'un contrat GraphQL (ticket docflow 9a218c2b, choix « b » de Gael) : la
// même vue que la page publique et le PDF, calculée par le serveur
// (`backend/src/ossie_studio/contrats/pdf/graphql.py`), avec les mêmes mots
// (`graphqlReadable.*`). Les opérations par racine, puis les types par sorte ; chaque nom de
// type mène à sa description plus bas.

const ROOT_VERB: Record<GraphqlRoot, string> = { query: 'get', mutation: 'post', subscription: 'patch' }

/** Les descriptions arrivent en HTML rendu par le serveur depuis le Markdown, sans HTML
 * brut (échappé) ni image (remplacée par son texte) : rien ne s'exécute ni ne se charge. */
function Description({ html, className = 'gql-desc' }: { html: string; className?: string }) {
  if (!html) return null
  return <div className={className} dangerouslySetInnerHTML={{ __html: html }} />
}

/** Va à la description d'un type, dans la vue, sans changer l'adresse de la page. */
function jump(anchor: string) {
  return (event: MouseEvent<HTMLAnchorElement>) => {
    const target = document.getElementById(anchor)
    if (!target) return
    event.preventDefault()
    target.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
    target.focus({ preventScroll: true })
  }
}

function TypeName({ type }: { type: GraphqlTypeText }) {
  const { t } = useTranslation()
  const name = type.anchor ? (
    <a href={`#${type.anchor}`} onClick={jump(type.anchor)}>
      {type.name}
    </a>
  ) : (
    type.name
  )
  return (
    <span className="gql-type">
      <code>
        {type.before}
        {name}
        {type.after}
      </code>
      {type.undescribed ? <span className="pill">{t('graphqlReadable.undescribed')}</span> : null}
    </span>
  )
}

function Required({ required }: { required: boolean }) {
  const { t } = useTranslation()
  return (
    <span className={`pill ${required ? 'oas-required' : ''}`}>
      {required ? t('graphqlReadable.required') : t('graphqlReadable.optional')}
    </span>
  )
}

function Arguments({ items }: { items: GraphqlArgument[] }) {
  const { t } = useTranslation()
  if (items.length === 0) return <p className="muted">{t('graphqlReadable.nothingToGive')}</p>
  return (
    <ul>
      {items.map((a) => (
        <li key={a.name}>
          <strong className="mono">{a.name}</strong> <Required required={a.required} /> — <TypeName type={a.type} />
          <Description html={a.description} className="gql-desc small muted" />
        </li>
      ))}
    </ul>
  )
}

function Fields({ fields, inputs }: { fields: GraphqlField[]; inputs: boolean }) {
  const { t } = useTranslation()
  if (fields.length === 0) return <p className="muted">{t('graphqlReadable.noField')}</p>
  return (
    <div className="table-wrap">
      <table className="table gql-fields">
        <thead>
          <tr>
            <th>{t('graphqlReadable.field')}</th>
            <th>{t('graphqlReadable.type')}</th>
            <th>{t('graphqlReadable.description')}</th>
          </tr>
        </thead>
        <tbody>
          {fields.map((f) => (
            <tr key={f.name}>
              <td>
                <strong className="mono">{f.name}</strong> {inputs ? <Required required={f.required} /> : null}
              </td>
              <td>
                <TypeName type={f.type} />
              </td>
              <td>
                <Description html={f.description} />
                {f.arguments.length > 0 ? (
                  <div className="small">
                    <span className="muted">{t('graphqlReadable.arguments')}</span>{' '}
                    {f.arguments.map((a, index) => (
                      <span key={a.name}>
                        {index > 0 ? ', ' : null}
                        <span className="mono">{a.name}</span> : <TypeName type={a.type} />
                      </span>
                    ))}
                  </div>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function joined(items: ReactNode[]): ReactNode[] {
  return items.flatMap((item, index) => (index === 0 ? [item] : [', ', item]))
}

export function GraphqlReadableView({
  view,
  operationExtra,
}: {
  view: GraphqlView
  /** Ce que la fiche du contrat ajoute sous une opération (lien vers ses schémas). */
  operationExtra?: (label: string) => ReactNode
}) {
  const { t } = useTranslation()
  const counts = (['query', 'mutation', 'subscription'] as const)
    .map((root) => ({ root, count: view.roots.find((r) => r.root === root)?.operations.length ?? 0 }))
    .filter((c) => c.count > 0)
  const total = counts.reduce((sum, c) => sum + c.count, 0)
  const parts = counts.map((c) => t(`graphqlReadable.count.${c.root}`, { count: c.count }))
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} ${t('graphqlReadable.and')} ${parts.at(-1)}` : parts[0]
  const kinds = [...new Set(view.types.map((type) => type.kind))]
  return (
    <div className="oas-body gql" aria-label={t('graphqlReadable.label')}>
      <p className="oas-lead">{total === 0 ? t('graphqlReadable.noOperation') : t('graphqlReadable.lead', { count: total, list })}</p>
      {view.roots.length > 0 ? (
        <section aria-label={t('graphqlReadable.operations')}>
          <h3>{t('graphqlReadable.operations')}</h3>
          {view.roots.map((root) => (
            <div key={root.root} className="oas-group">
              <h4 id={root.anchor} tabIndex={-1}>
                {t(`graphqlReadable.root.${root.root}`)}
              </h4>
              <Description html={root.description} />
              {root.operations.map((op) => (
                <article key={op.label} className={`oas-op oas-op-${ROOT_VERB[root.root]}`} aria-label={op.label}>
                  <header className="gql-op-head">
                    <span className={`oas-verb oas-verb-${ROOT_VERB[root.root]}`}>{t(`graphqlReadable.badge.${root.root}`)}</span>
                    <span className="oas-path mono">{op.name}</span>
                  </header>
                  <div className="oas-op-body">
                    <p className="oas-sentence">{t(`graphqlReadable.sentence.${root.root}`)}</p>
                    <Description html={op.description} />
                    <div className="oas-columns">
                      <div className="oas-col oas-give">
                        <h5>{t('graphqlReadable.give')}</h5>
                        <Arguments items={op.arguments} />
                      </div>
                      <div className="oas-col oas-get">
                        <h5>{t('graphqlReadable.get')}</h5>
                        <p>
                          <TypeName type={op.type} />
                        </p>
                      </div>
                    </div>
                    <p className="small">
                      <span className="muted">{t('graphqlReadable.technical')}</span> <span className="mono">{op.label}</span>
                    </p>
                    {operationExtra?.(op.label)}
                  </div>
                </article>
              ))}
            </div>
          ))}
        </section>
      ) : null}
      {view.types.length > 0 ? (
        <section aria-label={t('graphqlReadable.types')}>
          <h3>{t('graphqlReadable.types')}</h3>
          {kinds.map((kind: GraphqlKind) => (
            <div key={kind} className="oas-group">
              <h4>{t(`graphqlReadable.kind.${kind}`)}</h4>
              {view.types
                .filter((type) => type.kind === kind)
                .map((type) => (
                  <article key={type.name} id={type.anchor} tabIndex={-1} className="gql-type-card" aria-label={type.name}>
                    <h5>
                      <span className="mono">{type.name}</span> <span className="muted">· {t(`graphqlReadable.kindLabel.${kind}`)}</span>
                    </h5>
                    <Description html={type.description} />
                    {type.interfaces.length > 0 ? (
                      <p>
                        {t('graphqlReadable.implements')} {joined(type.interfaces.map((i) => <TypeName key={i.name} type={i} />))}
                      </p>
                    ) : null}
                    {kind === 'object' || kind === 'interface' || kind === 'input' ? (
                      <Fields fields={type.fields} inputs={kind === 'input'} />
                    ) : null}
                    {kind === 'enum' ? (
                      <p>
                        {t('graphqlReadable.values')}{' '}
                        {joined(type.values.map((v) => <code key={v}>{v}</code>))}
                      </p>
                    ) : null}
                    {kind === 'union' ? (
                      <p>
                        {t('graphqlReadable.members')} {joined(type.members.map((m) => <TypeName key={m.name} type={m} />))}
                      </p>
                    ) : null}
                    {kind === 'scalar' && !type.description ? <p className="muted">{t('graphqlReadable.scalarHint')}</p> : null}
                  </article>
                ))}
            </div>
          ))}
        </section>
      ) : null}
    </div>
  )
}
