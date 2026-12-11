import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import type { ImportReadingNote } from '../apiClient'

// Colonnes renommées à la lecture du fichier (décision de Gael, ticket a05d54fb) : la
// seconde colonne d'un même en-tête est lue sous `date_2` au lieu d'être perdue. La
// personne doit le voir, pour l'écrire dans le template et les correspondances.
// Cellules au-delà de l'en-tête (décision de Gael du 11/12/2026, ticket bc637374) : la
// ligne est lue, les cellules en trop ne le sont pas ; la note cite les premières lignes.
function noteText(t: TFunction, n: ImportReadingNote): string {
  if (n.code === 'header_renamed')
    return t('refImportHeaderRenamed', { column: n.column, renamed: n.renamed, position: n.position })
  const lines = n.lines.join(', ')
  const more = n.count - n.lines.length
  if (more > 0) return t('refImportExtraCellsMore', { lines, count: more, columns: n.columns })
  return t('refImportExtraCells', { lines, count: n.lines.length, columns: n.columns })
}

export function ImportReadingNotes({ notes }: { notes?: ImportReadingNote[] }) {
  const { t } = useTranslation()
  if (!notes || notes.length === 0) return null
  return (
    <ul className="plain-list muted small" aria-label={t('refImportReadingNotes')}>
      {notes.map((n) => (
        <li key={n.code === 'header_renamed' ? `${n.code}-${n.position}` : n.code}>{noteText(t, n)}</li>
      ))}
    </ul>
  )
}
