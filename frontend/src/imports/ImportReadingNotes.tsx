import { useTranslation } from 'react-i18next'
import type { ImportReadingNote } from '../apiClient'

// Colonnes renommées à la lecture du fichier (décision de Gael, ticket a05d54fb) : la
// seconde colonne d'un même en-tête est lue sous `date_2` au lieu d'être perdue. La
// personne doit le voir, pour l'écrire dans le template et les correspondances.
export function ImportReadingNotes({ notes }: { notes?: ImportReadingNote[] }) {
  const { t } = useTranslation()
  if (!notes || notes.length === 0) return null
  return (
    <ul className="plain-list muted small" aria-label={t('refImportReadingNotes')}>
      {notes.map((n) => (
        <li key={n.position}>
          {t('refImportHeaderRenamed', { column: n.column, renamed: n.renamed, position: n.position })}
        </li>
      ))}
    </ul>
  )
}
