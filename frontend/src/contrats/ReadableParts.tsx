import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { ReadableTypeText } from '../apiClient'

// Ce que les lectures faciles servies par le serveur (GraphQL, ticket 9a218c2b ; WSDL, ticket
// 48c488ed) ont en commun : un type cité, avec le lien vers sa description dans la vue ou la
// mention « non décrit », et la pastille obligatoire / facultatif. Les mêmes mots que la page
// publique et le PDF (`backend/src/ossie_studio/contrats/pdf/api.py`).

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

export function Required({ required }: { required: boolean }) {
  const { t } = useTranslation()
  return (
    <span className={`pill ${required ? 'oas-required' : ''}`}>
      {required ? t('apiReadable.required') : t('apiReadable.optional')}
    </span>
  )
}
