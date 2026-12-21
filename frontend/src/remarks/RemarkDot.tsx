import { useTranslation } from 'react-i18next'
import { useRemarkMarks } from './marks'

/** La pastille d'une propriété commentée (epic « Remarques », ticket 2) : le nombre de
 * remarques ouvertes qui la visent ; un clic ouvre l'onglet « Remarques » filtré sur
 * elle. Rien sans le droit, ni sans remarque ouverte. `subtree` : une ligne repliée
 * (objet ou liste imbriqués) compte aussi les remarques sur ce qu'elle cache. */
export function RemarkDot({ path, label, subtree = false }: { path: string; label: string; subtree?: boolean }) {
  const { t } = useTranslation()
  const marks = useRemarkMarks()
  const count = marks?.count(path, subtree) ?? 0
  if (!marks || count === 0) return null
  const text = t('remarksDotLabel', { count, name: label })
  return (
    <button
      type="button"
      className="remark-dot"
      aria-label={text}
      title={text}
      onClick={(e) => {
        // La ligne ne s'ouvre pas en édition : on regarde ses remarques.
        e.stopPropagation()
        marks.show(path)
      }}
    >
      {count}
    </button>
  )
}
