import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { WSDL_PATTERNS } from '../apiClient'
import type { WsdlField, WsdlKind, WsdlMessage, WsdlOperation, WsdlRestriction, WsdlStructure, WsdlView } from '../apiClient'
import { PlainText, Required, TypeName } from './ReadableParts'

// Lecture facile d'un contrat WSDL (ticket docflow 48c488ed, choix « b » de Gael) : la même
// vue que la page publique et le PDF, calculée par le serveur
// (`backend/src/ossie_studio/contrats/pdf/wsdl.py`), avec les mêmes mots (`wsdlReadable.*`).
// Les services et leurs adresses, les opérations par interface (ce qu'on envoie, ce qu'on
// reçoit, les erreurs), puis les types XSD ; chaque nom de type mène à sa description.
// Un WSDL 2.0 (ticket 9ea15661) dit en plus sa version, le motif d'échange de chaque
// opération, les opérations reçues d'une interface étendue et les contenus spéciaux
// (`#any`, `#none`, `#other`).

function joined(items: ReactNode[], separator = ', '): ReactNode[] {
  return items.flatMap((item, index) => (index === 0 ? [item] : [separator, item]))
}

function Rules({ restriction, className }: { restriction: WsdlRestriction; className?: string }) {
  const { t } = useTranslation()
  const lines: ReactNode[] = []
  if (restriction.values.length > 0) {
    lines.push(
      <>
        {t('wsdlReadable.values')} {joined(restriction.values.map((v) => <code key={v}>{v}</code>))}
      </>,
    )
  }
  if (restriction.facets.length > 0) {
    lines.push(
      joined(
        restriction.facets.map((f) => (
          <span key={f.facet}>
            {t(`wsdlReadable.facet.${f.facet}`)} <code>{f.value}</code>
          </span>
        )),
        ' · ',
      ),
    )
  }
  if (restriction.item) {
    lines.push(
      <>
        {t('wsdlReadable.item')} <TypeName type={restriction.item} />
      </>,
    )
  }
  if (restriction.members.length > 0) {
    lines.push(
      <>
        {t('wsdlReadable.members')} {joined(restriction.members.map((m) => <TypeName key={m.name} type={m} />))}
      </>,
    )
  }
  return (
    <>
      {lines.map((line, index) => (
        <p key={index} className={className}>
          {line}
        </p>
      ))}
    </>
  )
}

/** Les champs à plat : un champ d'une structure anonyme s'écrit `parent.champ`. */
function flatten(fields: WsdlField[], prefix = ''): { path: string; field: WsdlField }[] {
  return fields.flatMap((field) => {
    const path = `${prefix}${field.name}`
    return [{ path, field }, ...flatten(field.fields, `${path}.`)]
  })
}

function Pills({ field }: { field: WsdlField }) {
  const { t } = useTranslation()
  return (
    <>
      {field.choice ? <span className="pill">{t('wsdlReadable.choice')}</span> : <Required required={field.required} />}
      {field.repeated ? <span className="pill">{t('wsdlReadable.repeated')}</span> : null}
      {field.attribute ? <span className="pill">{t('wsdlReadable.attribute')}</span> : null}
    </>
  )
}

function Fields({ fields }: { fields: WsdlField[] }) {
  const { t } = useTranslation()
  return (
    <div className="table-wrap">
      <table className="table gql-fields">
        <thead>
          <tr>
            <th>{t('apiReadable.field')}</th>
            <th>{t('apiReadable.type')}</th>
            <th>{t('apiReadable.description')}</th>
          </tr>
        </thead>
        <tbody>
          {flatten(fields).map(({ path, field }) =>
            field.group ? (
              // Un groupe absent du fichier (ticket dd80c797) : ses champs sont inconnus.
              <tr key={`#${path}`}>
                <td>
                  <span className="muted">{t('wsdlReadable.groupFields')}</span>
                </td>
                <td>
                  <TypeName type={field.type} />
                </td>
                <td />
              </tr>
            ) : (
              <tr key={path}>
                <td>
                  <strong className="mono">{path}</strong> <Pills field={field} />
                </td>
                <td>
                  {field.type.name ? <TypeName type={field.type} /> : <span className="muted">{t('wsdlReadable.structure')}</span>}
                  {field.restriction ? <Rules restriction={field.restriction} className="small" /> : null}
                </td>
                <td>
                  <PlainText text={field.description} />
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </div>
  )
}

function Structure({ structure, empty }: { structure: WsdlStructure; empty: boolean }) {
  const { t } = useTranslation()
  const nothing = !structure.base && !structure.content && !structure.restriction && structure.fields.length === 0
  return (
    <>
      {structure.base ? (
        <p>
          {t(`wsdlReadable.derivation.${structure.derivation || 'type'}`)} <TypeName type={structure.base} />
        </p>
      ) : null}
      {structure.content ? (
        <p>
          {t('wsdlReadable.content')} <TypeName type={structure.content} />
        </p>
      ) : null}
      {structure.restriction ? <Rules restriction={structure.restriction} /> : null}
      {structure.fields.length > 0 ? <Fields fields={structure.fields} /> : null}
      {nothing && empty ? <p className="muted">{t('apiReadable.noField')}</p> : null}
    </>
  )
}

function Message({ message }: { message: WsdlMessage | null }) {
  const { t } = useTranslation()
  if (!message) return <p className="muted">{t('wsdlReadable.nothing')}</p>
  if (message.content) {
    return (
      <p className="muted">
        {message.name ? `${message.name} — ` : null}
        {t(`wsdlReadable.contents.${message.content}`)}
      </p>
    )
  }
  if (message.undescribed) {
    return (
      <p>
        <TypeName type={{ before: '', name: message.message, after: '', anchor: '', undescribed: true }} />
      </p>
    )
  }
  if (message.parts.length === 0) return <p className="muted">{t('wsdlReadable.emptyMessage')}</p>
  return (
    <>
      {message.parts.map((part) => (
        <div key={part.name} className="wsdl-part">
          <p>
            {part.name ? <span className="muted">{part.name} — </span> : null}
            <TypeName type={part.type} />
          </p>
          {part.structure ? <Structure structure={part.structure} empty={false} /> : null}
        </div>
      ))}
    </>
  )
}

type Sentence = 'request' | 'one_way' | 'notification' | 'solicit'

// WSDL 2.0 : la phrase d'une opération suit son motif d'échange.
const PATTERN_SENTENCES: Record<(typeof WSDL_PATTERNS)[number], Sentence> = {
  'in-out': 'request',
  'in-opt-out': 'request',
  'in-only': 'one_way',
  'robust-in-only': 'one_way',
  'out-in': 'solicit',
  'out-opt-in': 'solicit',
  'out-only': 'notification',
  'robust-out-only': 'notification',
}

function knownPattern(pattern: string | undefined): pattern is (typeof WSDL_PATTERNS)[number] {
  return (WSDL_PATTERNS as readonly string[]).includes(pattern ?? '')
}

function sentence(op: WsdlOperation): Sentence {
  if (knownPattern(op.pattern)) return PATTERN_SENTENCES[op.pattern]
  if (op.input && op.output) return 'request'
  return op.input ? 'one_way' : 'notification'
}

function Pattern({ pattern }: { pattern: string }) {
  const { t } = useTranslation()
  return (
    <p className="small">
      <span className="muted">{t('wsdlReadable.patternLabel')}</span>{' '}
      {knownPattern(pattern) ? t(`wsdlReadable.pattern.${pattern}`) : <span className="mono">{pattern}</span>}
    </p>
  )
}

export function WsdlReadableView({
  view,
  operationExtra,
}: {
  view: WsdlView
  /** Ce que la fiche du contrat ajoute sous une opération (lien vers ses schémas). */
  operationExtra?: (label: string) => ReactNode
}) {
  const { t } = useTranslation()
  // Une opération héritée (WSDL 2.0) ne compte qu'une fois.
  const total = view.interfaces.reduce((sum, i) => sum + i.operations.filter((op) => !op.inherited).length, 0)
  const kinds = [...new Set(view.types.map((type) => type.kind))]
  return (
    <div className="oas-body wsdl" aria-label={t('wsdlReadable.label')}>
      <p className="oas-lead">{total === 0 ? t('wsdlReadable.noOperation') : t('wsdlReadable.lead', { count: total })}</p>
      {view.version ? <p className="small">{t('wsdlReadable.version', { version: view.version })}</p> : null}
      <PlainText text={view.description} />
      <section aria-label={t('wsdlReadable.services')}>
        <h3>{t('wsdlReadable.services')}</h3>
        {view.services.length === 0 ? <p className="muted">{t('wsdlReadable.noService')}</p> : null}
        {view.services.map((service) => (
          <div key={service.name} className="oas-group">
            <h4>{service.name}</h4>
            <PlainText text={service.description} />
            {service.ports.length > 0 ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('wsdlReadable.port')}</th>
                      <th>{t('wsdlReadable.address')}</th>
                      <th>{t('wsdlReadable.protocol')}</th>
                      <th>{t('wsdlReadable.style')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {service.ports.map((port) => (
                      <tr key={port.name}>
                        <td className="mono">{port.name}</td>
                        <td>{port.address ? <code>{port.address}</code> : <span className="muted">{t('wsdlReadable.noAddress')}</span>}</td>
                        <td>{port.protocol || '—'}</td>
                        <td>{port.style || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </div>
        ))}
      </section>
      {view.interfaces.length > 0 ? (
        <section aria-label={t('wsdlReadable.operations')}>
          <h3>{t('wsdlReadable.operations')}</h3>
          {view.interfaces.map((item) => (
            <div key={item.name} className="oas-group">
              <h4>{t('wsdlReadable.interface', { name: item.name })}</h4>
              <PlainText text={item.description} />
              {item.operations.map((op) => (
                <article key={op.label} className="oas-op oas-op-post" aria-label={op.label}>
                  <header className="gql-op-head">
                    <span className="oas-verb oas-verb-post">{t('wsdlReadable.badge')}</span>
                    <span className="oas-path mono">{op.name}</span>
                  </header>
                  <div className="oas-op-body">
                    {op.inherited ? <p className="muted">{t('wsdlReadable.inherited', { name: op.inherited })}</p> : null}
                    <p className="oas-sentence">{t(`wsdlReadable.sentence.${sentence(op)}`)}</p>
                    {op.pattern ? <Pattern pattern={op.pattern} /> : null}
                    <PlainText text={op.description} />
                    <div className="oas-columns">
                      <div className="oas-col oas-give">
                        <h5>{t('wsdlReadable.send')}</h5>
                        <Message message={op.input} />
                      </div>
                      <div className="oas-col oas-get">
                        <h5>{t('wsdlReadable.receive')}</h5>
                        <Message message={op.output} />
                      </div>
                    </div>
                    {op.faults.length > 0 ? (
                      <div className="wsdl-faults">
                        <h5>{t('wsdlReadable.faults')}</h5>
                        {op.faults.map((fault) => (
                          <Message key={fault.name} message={fault} />
                        ))}
                      </div>
                    ) : null}
                    {op.action ? (
                      <p className="small">
                        <span className="muted">{t('wsdlReadable.action')}</span> <span className="mono">{op.action}</span>
                      </p>
                    ) : null}
                    {operationExtra?.(op.label)}
                  </div>
                </article>
              ))}
            </div>
          ))}
        </section>
      ) : null}
      {view.types.length > 0 ? (
        <section aria-label={t('wsdlReadable.types')}>
          <h3>{t('wsdlReadable.types')}</h3>
          {kinds.map((kind: WsdlKind) => (
            <div key={kind} className="oas-group">
              <h4>{t(`wsdlReadable.kind.${kind}`)}</h4>
              {view.types
                .filter((type) => type.kind === kind)
                .map((type) => (
                  <article key={type.anchor} id={type.anchor} tabIndex={-1} className="gql-type-card" aria-label={type.name}>
                    <h5>
                      <span className="mono">{type.name}</span> <span className="muted">· {t(`wsdlReadable.kindLabel.${kind}`)}</span>
                    </h5>
                    <PlainText text={type.description} />
                    <Structure structure={type} empty />
                  </article>
                ))}
            </div>
          ))}
        </section>
      ) : null}
      {view.imports.length > 0 ? (
        <section aria-label={t('wsdlReadable.imports')}>
          <h3>{t('wsdlReadable.imports')}</h3>
          <p>{t('wsdlReadable.importsHint')}</p>
          <ul>
            {view.imports.map((location) => (
              <li key={location}>
                <code>{location}</code>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}
