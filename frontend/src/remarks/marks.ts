import { createContext, useContext } from 'react'

// Les marqueurs des remarques sur l'objet regardé (epic « Remarques », ticket 2) : le
// badge de la fiche et la pastille d'une propriété commentée. Ce module ne dépend que de
// React, pour que la property grid, commune à toute l'application, le lise sans tirer
// le volet droit avec elle.

/** Ce qu'il faut d'une remarque pour la compter. */
export interface CountedRemark {
  property_path: string | null
  resolved_at: string | null
}

/** Une remarque compte tant qu'elle est ouverte (non résolue). */
export function isOpen(remark: CountedRemark): boolean {
  return remark.resolved_at === null
}

/** La remarque vise-t-elle cette propriété ? Avec `subtree`, aussi tout ce qui est
 * dessous (`proprietes.adresse` couvre `proprietes.adresse.ville`). */
export function targets(remark: CountedRemark, path: string, subtree: boolean): boolean {
  const own = remark.property_path
  if (own === null) return false
  return own === path || (subtree && own.startsWith(`${path}.`))
}

/** Les marqueurs de l'objet regardé, pour qui a le droit « Remarques » ; null sinon. */
export interface RemarkMarks {
  /** Le nombre de remarques ouvertes sur cette propriété (chemin dans le fichier de
   * l'objet), et sur ce qui est dessous avec `subtree`. */
  count: (path: string, subtree: boolean) => number
  /** Ouvre l'onglet « Remarques », filtré sur cette propriété ; null : toutes. */
  show: (path: string | null) => void
}

export const RemarkMarksContext = createContext<RemarkMarks | null>(null)

export function useRemarkMarks(): RemarkMarks | null {
  return useContext(RemarkMarksContext)
}
