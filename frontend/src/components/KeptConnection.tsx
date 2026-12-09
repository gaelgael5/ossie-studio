import { useTranslation } from 'react-i18next'
import type { SourceConnectionRef, SourceItem } from '../apiClient'

// Ticket 2539ed94 : depuis les connexions par personne, la connexion d'une source peut être
// celle d'un collègue qui ne la partage pas. Elle manque alors à la liste des connexions que
// je vois, mais la source appartient à l'espace : le serveur accepte qu'une modification
// renvoie ce même slug (`prepare_manifest`, `kept`), en verrouillant la cible qu'elle lit
// (ticket 3bd09538). On n'élargit pas la liste des connexions visibles (règle du 08/12) :
// l'écran garde seulement le slug cité par la source.

/** La connexion d'une source en modification, quand elle n'est pas parmi celles que je vois
 * (autre propriétaire, ou introuvable) ; null sinon, ou tant que la liste n'est pas lue. */
export function hiddenKeptConnection(
  source: SourceItem | undefined,
  visible: { slug: string }[] | undefined,
): SourceConnectionRef | null {
  const kept = source?.connection
  if (!kept?.slug || visible === undefined) return null
  return visible.some((c) => c.slug === kept.slug) ? null : kept
}

/** Libellé lisible de la connexion gardée (introuvable : on le dit). */
export function useKeptConnectionText(): (kept: SourceConnectionRef) => string {
  const { t } = useTranslation()
  return (kept) =>
    kept.kind === 'missing'
      ? t('keptConnectionMissing', { slug: kept.slug })
      : t('keptConnectionOther', { label: kept.label || kept.slug })
}

/** La connexion gardée, en lecture : elle ne se change pas ici, sa cible non plus. */
export function KeptConnectionNote({ id, kept }: { id: string; kept: SourceConnectionRef }) {
  const { t } = useTranslation()
  const text = useKeptConnectionText()
  return (
    <>
      <span id={id} className="muted">
        {text(kept)}
      </span>
      {kept.kind === 'missing' ? null : <span className="field-hint">{t('keptConnectionHint')}</span>}
    </>
  )
}
