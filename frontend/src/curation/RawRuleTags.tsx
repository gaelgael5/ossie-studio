import { useTranslation } from 'react-i18next'
import type { RawRuleTag } from '../apiClient'

/**
 * Tags posés par les règles sur l'objet raw d'origine d'un asset (ticket c3439b15),
 * en lecture : jamais de bouton pour les retirer, ils se gèrent dans l'Explorateur
 * raw. Contour pointillé (`inherited`) comme les tags hérités d'un contrat, pour
 * qu'on ne les confonde pas avec les tags de l'asset posés à côté.
 */
export function RawRuleTags({ tags }: { tags: RawRuleTag[] }) {
  const { t } = useTranslation()
  return (
    <>
      {tags.map((tag) => (
        <span
          key={tag.tag}
          className="raw-tag inherited"
          title={
            tag.via_title
              ? `${t('rawRuleTagTitle', { rule: tag.rule_name })} — ${t('rawTagInherited', { from: tag.via_title })}`
              : t('rawRuleTagTitle', { rule: tag.rule_name })
          }
        >
          {tag.tag}
        </span>
      ))}
    </>
  )
}
