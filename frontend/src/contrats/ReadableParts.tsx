import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { ReadableTypeText } from '../apiClient'

// Ce que les lectures faciles servies par le serveur (GraphQL, ticket 9a218c2b ; WSDL, ticket
// 48c488ed ; Avro, ticket c25b606e) ont en commun : un type cité, avec le lien vers sa
// description dans la vue ou la mention « non décrit », la pastille obligatoire / facultatif,
// et la documentation du fichier écrite en texte. Les mêmes mots que la page publique et le
// PDF (`backend/src/ossie_studio/contrats/pdf/api.py`).

/** Va à la description d'un type, dans la vue, sans changer l'adresse de la page. */
export function jump(anchor: string) {
  return (event: MouseEvent<HTMLAnchorElement>) => {
    const target = document.getElementById(anchor)
    if (!target) return
    event.preventDefault()
    target.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
    target.focus({ preventScroll: true })
  }
}

export function TypeName({ type }: { type: ReadableTypeText }) {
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
      {type.undescribed ? <span className="pill">{t('apiReadable.undescribed')}</span> : null}
    </span>
  )
}

/** Un texte du fichier (documentation WSDL, XSD ou Avro) : du texte, jamais du HTML. */
export function PlainText({ text, className = 'gql-desc readable-text' }: { text: string; className?: string }) {
  if (!text) return null
  return (
    <>
      {text.split('\n\n').map((paragraph, index) => (
        <p key={index} className={className}>
          {paragraph}
        </p>
      ))}
    </>
  )
}

export function Required({ required }: { required: boolean }) {
  const { t } = useTranslation()
  return (
    <span className={`pill ${required ? 'oas-required' : ''}`}>
      {required ? t('apiReadable.required') : t('apiReadable.optional')}
    </span>
  )
}
