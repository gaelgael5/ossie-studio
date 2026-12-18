import { useTranslation } from 'react-i18next'
import type { SourceItem } from '../apiClient'

// Ticket d6c0e8f2 : une source ne cite qu'une connexion de son espace. Une source écrite
// avant cette règle (connexion personnelle), ou poussée dans le dépôt de l'espace avec une
// autre connexion, n'est plus collectée : à sa modification, l'écran le dit et fait
// choisir une connexion de l'espace. Le serveur refuse de toute façon l'autre connexion.

/** Le slug cité par la source en modification quand ce n'est pas une connexion de l'espace
 * du bon genre ; null sinon, ou tant que la liste n'est pas lue. */
export function connectionOutsideSpace(
  source: SourceItem | undefined,
  inSpace: { slug: string }[] | undefined,
): string | null {
  const slug = source?.connection?.slug
  if (!slug || inSpace === undefined) return null
  return inSpace.some((c) => c.slug === slug) ? null : slug
}

/** Le message sous la liste des connexions : la connexion citée n'est pas de l'espace. */
export function OutsideSpaceNote({ slug }: { slug: string }) {
  const { t } = useTranslation()
  return (
    <span className="field-hint text-warn" role="status">
      {t('sourceConnectionOutsideSpace', { slug })}
    </span>
  )
}
