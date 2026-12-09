import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { AvroField, AvroKind, AvroLogical, AvroMessage, AvroType, AvroView } from '../apiClient'
import { PlainText, Required, TypeName } from './ReadableParts'

// Lecture facile d'un contrat Avro (ticket docflow c25b606e, choix « b » de Gael) : la même
// vue que la page publique et le PDF, calculée par le serveur
// (`backend/src/ossie_studio/contrats/pdf/avro.py`), avec les mêmes mots (`avroReadable.*`).
// La présentation, les messages d'un protocole (paramètres, réponse, erreurs, sans réponse),
// puis les types nommés ; chaque nom de type mène à sa description.

function joined(items: ReactNode[], separator = ', '): ReactNode[] {
  return items.flatMap((item, index) => (index === 0 ? [item] : [separator, item]))
}

/** Le sens d'un type logique : « Horodatage (date et heure UTC), en millisecondes ». */
function useLogicalNote(): (logical: AvroLogical) => string {
  const { t } = useTranslation()
  return (logical) => {
    if (logical.name !== 'decimal') return t(`avroReadable.logical.${logical.name}`)
    if (logical.precision === null) return t('avroReadable.logical.decimalFree')
    if (!logical.scale) return t('avroReadable.logical.decimalInteger', { precision: logical.precision })
    return t('avroReadable.logical.decimal', { precision: logical.precision, scale: logical.scale })
  }
}

function LogicalNotes({ logical, className }: { logical: AvroLogical[]; className?: string }) {
  const note = useLogicalNote()
  return (
    <>
      {logical.map((item) => (
        <p key={`${item.name}-${item.precision}-${item.scale}`} className={className}>
          {note(item)}
        </p>
      ))}
    </>
  )
}

/** Un type écrit en morceaux (`array<`, `Element`, `>`), et le sens de ses types logiques. */
function TypeWritten({ type, noteClass = 'small' }: { type: AvroType; noteClass?: string }) {
  return (
    <>
      {type.parts.map((part, index) => (
        <TypeName key={index} type={part} />
      ))}
      <LogicalNotes logical={type.logical} className={noteClass} />
    </>
  )
}

function Fields({ fields, heading }: { fields: AvroField[]; heading: string }) {
  const { t } = useTranslation()
  return (
    <div className="table-wrap">
      <table className="table gql-fields">
        <thead>
          <tr>
            <th>{heading}</th>
            <th>{t('apiReadable.type')}</th>
            <th>{t('apiReadable.description')}</th>
          </tr>
        </thead>
        <tbody>
          {fields.map((field) => (
            <tr key={field.name}>
              <td>
                <strong className="mono">{field.name}</strong> <Required required={field.required} />
              </td>
              <td>
                <TypeWritten type={field.type} />
                {field.default !== null ? (
                  <p className="small">
                    {t('avroReadable.default')} <code>{field.default}</code>
                  </p>
                ) : null}
              </td>
              <td>
                <PlainText text={field.description} />
                {field.aliases.length > 0 ? (
                  <p className="small">
                    {t('avroReadable.aliases')} {joined(field.aliases.map((a) => <code key={a}>{a}</code>))}
                  </p>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function sentence(message: AvroMessage): 'request' | 'empty' | 'one_way' {
  if (message.one_way) return 'one_way'
  return message.response ? 'request' : 'empty'
}

export function AvroReadableView({
  view,
  operationExtra,
}: {
  view: AvroView
  /** Ce que la fiche du contrat ajoute sous un message (lien vers ses schémas). */
  operationExtra?: (label: string) => ReactNode
}) {
  const { t } = useTranslation()
  const kinds = [...new Set(view.types.map((type) => type.kind))]
  const lead =
    view.form === 'schema'
      ? t('avroReadable.leadSchema', { count: view.types.length })
      : view.messages.length === 0
        ? t('avroReadable.noMessage')
        : t('avroReadable.lead', { count: view.messages.length })
  return (
    <div className="oas-body avro" aria-label={t('avroReadable.label')}>
      <p className="oas-lead">{lead}</p>
      <dl className="avro-facts">
        <dt>{view.form === 'protocol' ? t('avroReadable.protocol') : t('avroReadable.mainType')}</dt>
        <dd>
          <code>{view.name}</code>
        </dd>
        <dt>{t('avroReadable.namespace')}</dt>
        <dd>{view.namespace ? <code>{view.namespace}</code> : <span className="muted">{t('avroReadable.noNamespace')}</span>}</dd>
      </dl>
      <PlainText text={view.description} />
      {view.messages.length > 0 ? (
        <section aria-label={t('avroReadable.messages')}>
          <h3>{t('avroReadable.messages')}</h3>
          {view.messages.map((message) => (
            <article key={message.label} className="oas-op oas-op-post" aria-label={message.label}>
              <header className="gql-op-head">
                <span className="oas-verb oas-verb-post">{t('avroReadable.badge')}</span>
                <span className="oas-path mono">{message.name}</span>
              </header>
              <div className="oas-op-body">
                <p className="oas-sentence">{t(`avroReadable.sentence.${sentence(message)}`)}</p>
                <PlainText text={message.description} />
                <div className="oas-columns">
                  <div className="oas-col oas-give">
                    <h5>{t('avroReadable.send')}</h5>
                    {message.request.length > 0 ? (
                      <Fields fields={message.request} heading={t('avroReadable.parameter')} />
                    ) : (
                      <p className="muted">{t('avroReadable.nothing')}</p>
                    )}
                  </div>
                  <div className="oas-col oas-get">
                    <h5>{t('avroReadable.receive')}</h5>
                    {message.response ? (
                      <div className="wsdl-part">
                        <TypeWritten type={message.response} noteClass="" />
                      </div>
                    ) : (
                      <p className="muted">{t('avroReadable.nothing')}</p>
                    )}
                  </div>
                </div>
                {message.errors.length > 0 ? (
                  <div className="wsdl-faults">
                    <h5>{t('avroReadable.errors')}</h5>
                    <ul>
                      {message.errors.map((error, index) => (
                        <li key={index}>
                          <TypeWritten type={error} />
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {operationExtra?.(message.label)}
              </div>
            </article>
          ))}
        </section>
      ) : null}
      {view.types.length > 0 ? (
        <section aria-label={t('avroReadable.types')}>
          <h3>{t('avroReadable.types')}</h3>
          {kinds.map((kind: AvroKind) => (
            <div key={kind} className="oas-group">
              <h4>{t(`avroReadable.kind.${kind}`)}</h4>
              {view.types
                .filter((type) => type.kind === kind)
                .map((type) => (
                  <article key={type.anchor} id={type.anchor} tabIndex={-1} className="gql-type-card" aria-label={type.name}>
                    <h5>
                      <span className="mono">{type.name}</span> <span className="muted">· {t(`avroReadable.kindLabel.${kind}`)}</span>
                    </h5>
                    {type.fullname !== type.name ? (
                      <p className="small">
                        <span className="muted">{t('avroReadable.fullname')}</span> <code>{type.fullname}</code>
                      </p>
                    ) : null}
                    <PlainText text={type.description} />
                    {type.aliases.length > 0 ? (
                      <p>
                        {t('avroReadable.aliases')} {joined(type.aliases.map((a) => <code key={a}>{a}</code>))}
                      </p>
                    ) : null}
                    {kind === 'enum' ? (
                      <>
                        <p>
                          {t('avroReadable.symbols')} {joined(type.symbols.map((s) => <code key={s}>{s}</code>))}
                        </p>
                        {type.default !== null ? (
                          <p>
                            {t('avroReadable.default')} <code>{type.default}</code>
                          </p>
                        ) : null}
                      </>
                    ) : kind === 'fixed' ? (
                      <>
                        <p>{t('avroReadable.size', { count: type.size ?? 0 })}</p>
                        <LogicalNotes logical={type.logical} />
                      </>
                    ) : type.fields.length > 0 ? (
                      <Fields fields={type.fields} heading={t('apiReadable.field')} />
                    ) : (
                      <p className="muted">{t('apiReadable.noField')}</p>
                    )}
                  </article>
                ))}
            </div>
          ))}
        </section>
      ) : null}
    </div>
  )
}
