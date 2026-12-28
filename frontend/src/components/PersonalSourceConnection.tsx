import { useTranslation } from 'react-i18next'
import type { SourceItem, SpaceConnections, SpacePersonalConnection } from '../apiClient'

// Ticket 7ed258bb : une source peut citer une connexion personnelle de son espace. Seul son
// propriétaire la choisit ; un administrateur garde celle que la source cite déjà. Les
// autres personnes ouvrent la source en lecture seule. Le serveur applique ces règles de
// toute façon : l'écran ne fait que les montrer.

/** L'identifiant de la connexion personnelle d'une autre personne que la source cite déjà :
 * gardée par un administrateur, elle ne s'explore pas (son jeton ne sert qu'à son
 * propriétaire pour cela). */
export const CITED_CONNECTION = 'cited'

/** Une connexion proposée dans le formulaire d'une source. */
export interface ConnectionChoice {
  id: string
  slug: string
  label: string
  identity?: string
  engine?: string
  personal?: boolean
}

/** Les connexions proposées : celles de l'espace, les connexions personnelles de la personne
 * dans l'espace, et la connexion personnelle d'une autre personne que la source cite déjà.
 * `keep` filtre selon le genre de la source (forge, moteur). */
export function sourceConnectionChoices(
  data: SpaceConnections | undefined,
  kind: 'forges' | 'databases',
  keep: (c: ConnectionChoice) => boolean,
  source?: SourceItem,
): ConnectionChoice[] {
  // Rien tant que la liste n'est pas lue : la connexion citée serait prise pour celle
  // d'une autre personne avant que les connexions de la personne n'arrivent.
  if (data === undefined) return []
  const inSpace: ConnectionChoice[] = data[kind] ?? []
  const mine: SpacePersonalConnection[] = data.personal?.[kind] ?? []
  const choices = [...inSpace, ...mine].filter(keep)
  const cited = source?.connection
  if (cited?.personal && !choices.some((c) => c.slug === cited.slug)) {
    const kept = {
      id: CITED_CONNECTION,
      slug: cited.slug,
      label: cited.label ?? cited.slug,
      identity: cited.owner_label ?? '',
      engine: cited.engine ?? source?.type,
      personal: true,
    }
    if (keep(kept)) choices.push(kept)
  }
  return choices
}

/** La connexion se parcourt (dépôts, branches, schémas) : pas celle d'une autre personne. */
export function explorable(connectionId: string): boolean {
  return connectionId !== '' && connectionId !== CITED_CONNECTION
}

/** Le libellé d'une option : la connexion, son détail, et la marque « personnelle ». */
export function useChoiceLabel(): (c: ConnectionChoice, detail: string | undefined) => string {
  const { t } = useTranslation()
  return (c, detail) =>
    [c.label, detail, c.personal ? t('connectionPersonalMark') : null].filter(Boolean).join(' · ')
}

/** La source cite une connexion qu'elle ne peut pas utiliser telle quelle : le motif que la
 * liste et la page de la source montrent à la place de « Valide » ; null sinon. Une
 * connexion hors de l'espace a déjà son propre motif (`connectionOutOfSpace`). */
export function connectionBlocked(source: SourceItem | undefined): string | null {
  const problem = source?.ok ? source.connection_problem : null
  return problem && problem !== 'source_connection_not_in_space' ? problem : null
}

/** Le message d'un motif de `connectionBlocked`. */
export function useBlockedMessage(): (source: SourceItem) => string {
  const { t } = useTranslation()
  return (source) =>
    t(`errors.${connectionBlocked(source) ?? ''}`, {
      connection: source.connection?.slug ?? '',
      owner: source.connection?.owner_label ?? '',
    })
}
